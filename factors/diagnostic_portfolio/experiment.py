from __future__ import annotations
from dataclasses import asdict, dataclass, field
import pandas as pd
import numpy as np

from typing import TYPE_CHECKING, Any, Literal
from collections.abc import Mapping, Iterable

from factors.diagnostic_portfolio.weights import MarketRankLSWeightStateMachine, TSInverseVolatilityWeightMachine, WeightStateMachine
from factors.models import INDEX_NAMES
from factors.diagnostic_portfolio.models import CostConfig, DiagnosticPortfolioResult, RebalanceConfig
from factors.diagnostic_portfolio.accounting import (
    DecisionRecord, DecisionLedger, compute_attribution_direction, 
    compute_attribution_product, compute_attribution_sector, compute_contribution, 
    compute_exposure, compute_nav, compute_performance, 
    compute_portfolio_returns, compute_weight_changes_turnover_cost
)
if TYPE_CHECKING:
    from factors.diagnostic_portfolio.models import DiagnosticSignal, DiagnosticPortfolioSpec
    from factors.models import ResearchDataset
    from data import EnvironmentConfig
    import datetime



_ACTIVE_WEIGHT_THRESHOLD = 1e-3

# ------------------------------------------------------------
# 类型
# ------------------------------------------------------------
@dataclass(frozen=True)
class _PanelArrays:
    """把 ragged long panel 展开成的三个 ``(T, P)`` 矩阵。

    行对应 ``timestamps``，列对应 ``products``；品种在该时点无数据的位置为
    缺失值（``eligible`` 为 False）。
    """

    signal: np.ndarray      # (T, P) float64
    eligible: np.ndarray    # (T, P) bool
    true_return: np.ndarray # (T, P) float64
    timestamps: pd.DatetimeIndex
    products: pd.Index

    @property
    def n_timestamps(self) -> int:
        return self.signal.shape[0]

    @property
    def n_products(self) -> int:
        return self.signal.shape[1]

@dataclass(frozen=True)
class AccountingArtifacts:
    weight_changes: pd.Series
    turnover: pd.Series
    decision_cost: pd.Series
    product_contributions: pd.Series
    portfolio_returns: pd.DataFrame
    nav: pd.DataFrame
    exposures: pd.DataFrame
    risk: pd.DataFrame | None
    product_attribution: pd.DataFrame
    direction_attribution: pd.DataFrame
    sector_attribution: pd.Series | None
    performance: pd.DataFrame
    status: pd.DataFrame | None
    warnings: tuple[str, ...]
    metadata: Mapping[str, Any]

@dataclass
class WeightResult:
    spec: DiagnosticPortfolioSpec
    warmup_timeline: pd.DatetimeIndex
    experiment_timeline: pd.DatetimeIndex
    target_weights: pd.Series
    rebalance_flags: pd.Series
    signal_name: str = ''
    warnings: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

# ------------------------------------------------------------
# 内部辅助函数
# ------------------------------------------------------------

def _verify_signal_index(signal_index: pd.MultiIndex, 
                         main_panel_index: pd.MultiIndex):
    """校验：信号索引全部在主面板索引集以内。"""
    if signal_index.equals(main_panel_index):
        return
    if not signal_index.isin(main_panel_index).all():
        raise ValueError(f'信号索引中存在不在主面板索引中的值。')

def _align_inputs(
        signal: DiagnosticSignal, 
        dataset: ResearchDataset,
    ) -> pd.DataFrame:
    """将研究主面板（main_panel）、品种池准入序列和交易信号序列
    拼接起来，合成一个 DataFrame 返回，Index[timestamp, product],
    columns 包含如下列: true_return, eligible, signal。

    Notes
    ------
        返回的数据是 ragged long panel（不是 full panel —— 索引为 [时间戳，品种] 
        的笛卡尔积）。因为品种上市时间有早有晚，早期必然存在品种不全，这是必然现象。
    """
    true_return_series = dataset.main_panel['True_Return'].rename('true_return')
    eligible = dataset.universe.eligible.copy().rename('eligible')
    signal_series = signal.values.copy().rename('signal')
    
    assert true_return_series.index.equals(eligible.index)
    _verify_signal_index(signal_series.index, true_return_series.index) # pyright: ignore[reportArgumentType]

    # 以主面板行集为左表，按 MultiIndex[timestamp, product] 对齐拼接；
    # 信号未覆盖的行保留为 NaN，信号多出的行被丢弃。
    # 这里日频是用的权威时间轴（因为构建日频主面板时，保留了Dominant_Contract 为缺失的行，实际的时间轴来自官方交易日历）；但更高频率（例如分钟级）数据由于丢弃了Dominant_Contract 为缺失的行，所以可能还需要建立一条更高频率下的权威时间轴？
    experiment_panel = pd.concat(
        [true_return_series, eligible, signal_series], axis=1
    ).reindex(true_return_series.index).sort_index(level=['timestamp','product'])
    return experiment_panel

def _build_panel_arrays(
        panel: pd.DataFrame,
        timeline: pd.DatetimeIndex,
        products: list[str],
) -> _PanelArrays:
    """把 ragged long panel 一次性展开成 ``(timestamp, product)`` 矩阵。

    展开后每个时点的一行就是全品种对齐好的切片，与权重机逐期 reindex 的
    结果一致；差异仅在于原本「不存在的 (时点, 品种) 组合」在这里是显式的
    缺失值。这样实验主循环里就不必逐期做 ``xs`` / ``reset_index`` /
    ``droplevel``，也不必逐期 reindex，主循环内只做 numpy 切片。

    Parameters
    ----------
    panel : pd.DataFrame
        研究主面板，Index[timestamp, product]，含 true_return / eligible /
        signal 三列。
    timeline : pd.DatetimeIndex
        全局时间轴；矩阵的行顺序与之完全一致。
    products : list of str
        参与组合的全部品种代码；矩阵的列顺序与之完全一致。

    Returns
    -------
    PanelArrays
        三个矩阵视图。

    Raises
    ------
    ValueError
        当 panel 索引不唯一、或索引层级名不是 timestamp/product 时抛出。

    Notes
    -----
    ``eligible`` 经 unstack 后缺失格为 NaN，使 bool 列退化为 object dtype，
    这里直接取成 bool 数组，以满足下游把它当掩码使用的要求。

    """
    if not panel.index.is_unique:
        raise ValueError('研究主面板索引必须唯一，才能展开成矩阵。')
    if list(panel.index.names) != list(INDEX_NAMES):
        raise ValueError(
            f'研究主面板索引层级名必须为 {list(INDEX_NAMES)}，'
            f'实际为 {list(panel.index.names)}。')

    def _matrix(column: str) -> np.ndarray:
        return panel[column].unstack(level='product')\
            .reindex(index=timeline, columns=products).to_numpy()

    return _PanelArrays(
        signal=_matrix('signal'),
        eligible=_matrix('eligible').astype(bool),
        true_return=_matrix('true_return'),
        timestamps=timeline,
        products=pd.Index(products, name=INDEX_NAMES[1]),
    )

def _build_weights_series(
        weights_matrix: np.ndarray,
        timestamps: pd.DatetimeIndex,
        products: pd.Index,
) -> pd.Series:
    """把 ``(T, P)`` 权重矩阵一次性展开成 ``Index[timestamp, product]`` 的 Series。

    等价于逐期构造 MultiIndex 再 ``concat``，但只做一次 levels/codes 组装，
    不经过 MultiIndex 与 Series 的反复重建。

    Parameters
    ----------
    weights_matrix : np.ndarray
        ``(T, P)`` 的权重矩阵。
    timestamps : pd.DatetimeIndex
        行时间戳。
    products : pd.Index
        列品种。

    Returns
    -------
    pd.Series
        dtype float64、name 为 ``'weight'`` 的权重序列。

    """
    n_t, n_p = weights_matrix.shape
    multi_index = pd.MultiIndex(
        levels=[pd.DatetimeIndex(timestamps, name=INDEX_NAMES[0]), products],
        codes=[np.repeat(np.arange(n_t, dtype=np.intp), n_p),
               np.tile(np.arange(n_p, dtype=np.intp), n_t)],
        names=list(INDEX_NAMES),
        verify_integrity=False,
    )
    return pd.Series(
        weights_matrix.ravel(), index=multi_index, name='weight', copy=False)



def _build_timeline(
        panel: pd.DataFrame, 
        start: datetime.date | pd.Timestamp | None,
        end: datetime.date | pd.Timestamp | None,
        warmup_periods: int = 0
) -> tuple[pd.DatetimeIndex, pd.DatetimeIndex]: # warmup_timeline, experiment_timeline
    """
    构造时间轴，返回 (warmup_timeline, experiment_timeline)。其中 experiment_timeline 从
    `start` 到 `end`（inclusive)，warmup_timeline 为实验开始前的暖机时间轴，起点为 `start` 向前
    推 `warmup_periods` 个点，最早不早于 `panel` 时间轴起点。
    
    """
    timeline_panel = pd.to_datetime(
        panel.index.get_level_values('timestamp').drop_duplicates().sort_values()
    )
    assert isinstance(timeline_panel, pd.DatetimeIndex)
    start_ts = pd.Timestamp(start) if start is not None else timeline_panel[0]
    end_ts = pd.Timestamp(end) if end is not None else timeline_panel[-1]
    if start_ts < timeline_panel[0]:
        raise ValueError(f'要求的实验开始时间 {start} 早于主面板最早时间 {timeline_panel[0]}。')
    if start_ts > timeline_panel[-1]:
        raise ValueError(f'要求的实验开始时间 {start} 晚于主面板最晚时间 {timeline_panel[-1]}。')
    if end_ts < timeline_panel[0]:
        raise ValueError(f'要求的实验结束时间 {end} 早于主面板最早时间 {timeline_panel[0]}。')
    if end_ts > timeline_panel[-1]:
        raise ValueError(f'要求的实验结束时间 {end} 晚于主面板最晚时间 {timeline_panel[-1]}。')
    if start_ts > end_ts:
        raise ValueError(f'要求的实验开始时间 {start} 晚于实验结束时间 {end}。')
    exp_start_loc = timeline_panel.get_indexer([start_ts], method='bfill')[0]
    assert exp_start_loc != -1
    warmup_start_loc = int(max(0, exp_start_loc - warmup_periods))
    experiment_timeline = timeline_panel[
        timeline_panel.slice_indexer(start_ts, end_ts)] # This would inclue both ends
    if len(experiment_timeline) == 0:
        raise ValueError(
            f'实验时间轴为空：start={start!r}, end={end!r}，'
            f'主面板时间范围为 [{timeline_panel[0]}, {timeline_panel[-1]}]。')
    return (
        timeline_panel[warmup_start_loc:exp_start_loc],
        experiment_timeline
    )


def _warmup_periods(spec: DiagnosticPortfolioSpec) -> int:
    if spec.harvest_profile.name == 'market_rank_ls':
        return 0
    elif spec.harvest_profile.name == 'ts_inv_vol_gross_one':
        assert spec.risk is not None
        return spec.risk.volatility_lookback
    elif spec.harvest_profile.name == 'ts_inv_vol_target_vol':
        assert spec.risk is not None
        assert isinstance(spec.risk.covariance_lookback, int)
        return max(spec.risk.volatility_lookback, spec.risk.covariance_lookback)
    raise ValueError(f'spec.harvest_profile.name: {spec.harvest_profile.name} not available.')
    

def __build_global_timeline(
        products: Iterable[str],
        start_date:  pd.Timestamp,
        end_date: pd.Timestamp,
        freq: str,
        env_config: EnvironmentConfig
    ) -> pd.DatetimeIndex:
    """
    严谨版（待实现）：
    构建组合实验的全局时间轴。
    品种时间轴 = [start_date, end_date] 和 [上市时间，退市时间] 的交集，再取交易日。

    全局时间轴= 品种1时间轴 ∪ 品种2时间轴 ∪ 品种3时间轴 ...
    """
    ...


def _build_rebalance_schedule(timeline: pd.DatetimeIndex,
                             config: RebalanceConfig) -> pd.Series[bool]:
    """构造再平衡标记序列——每个时间戳是否为调仓时点。
    返回 pd.Series[bool]，with DatetimeIndex。"""
    anchor = config.anchor
    interval = config.interval
    if anchor is None:
        anchor_loc = 0
    else:
        anchor_loc: int = timeline\
            .get_indexer([pd.Timestamp(anchor)], method='bfill')[0]
        if anchor_loc == -1:
            raise ValueError(f'所输入的再平衡配置锚点时间(anchor: {anchor})'
                             f'晚于全局时间轴最后一个时间戳 :{timeline[-1]}。')
        if anchor_loc > len(timeline) - 2:
            raise ValueError(f'再平衡配置中的锚点时间(anchor : {anchor})太晚'
                             f'其在 timeline 中的位置为 {anchor_loc}。'
                             f'目前只接受从第1:{timeline[0]}，至倒数第2: {timeline[-2]}。')
    _mask1 = np.arange(len(timeline)) >= anchor_loc
    _mask2 = (np.arange(len(timeline)) - anchor_loc) % interval == 0
    flags =  pd.Series(_mask1 & _mask2, index=timeline, name='rebalance_flags')
    flags.iloc[-1] = False # 将整条时间轴上最后一个时点设为“非调仓时点”。
    return flags



def _collect_date_range_metadata(
        signal_values: pd.Series | None, 
        target_weights: pd.Series,
        experiment_timeline: pd.DatetimeIndex | None
) -> Mapping[str, pd.Series]:
    """收集实验相关的时间范围信息。包括：
    1. 信号的第一次和最后一次非全 NaN 时期（信号的时间范围），找不到则为 None。
    2. 目标权重的第一次、最后一次非零 gross_exposure 时期（实际策略运作的时间范围），
    找不到同为None。
    3. 实验运行的时间轴起点和终点。
    """
    # 1. signal
    if isinstance(signal_values, pd.Series):
        first_signal_index = signal_values.first_valid_index()
        last_signal_index = signal_values.last_valid_index()
        first_signal_valid_ts = None if first_signal_index is None \
            else first_signal_index[0] # pyright: ignore[reportIndexIssue]
        last_signal_valid_ts = None if last_signal_index is None \
            else last_signal_index[0] # pyright: ignore[reportIndexIssue]
    else:
        first_signal_valid_ts = None
        last_signal_valid_ts = None
    # 2. 权重
    _w = target_weights.where(target_weights != 0)
    first_nonzero_index = _w.first_valid_index()
    last_nonzero_index = _w.last_valid_index()
    first_nonzero_gross_expsoure_ts = None if first_nonzero_index is None \
        else first_nonzero_index[0] # pyright: ignore[reportIndexIssue]
    last_nonzero_gross_expsoure_ts = None if last_nonzero_index is None \
        else last_nonzero_index[0] # pyright: ignore[reportIndexIssue]
    # 3. 实验时间轴
    first_experiment_timeline_ts = experiment_timeline[0] if experiment_timeline is not None else None
    last_experiment_timeline_ts = experiment_timeline[-1] if experiment_timeline is not None else None

    date_range_meta = pd.Series(
        {
            'first_signal_valid_timestamp': first_signal_valid_ts,
            'last_signal_valid_timestamp': last_signal_valid_ts,
            'first_nonzero_gross_exposure_timestamp': first_nonzero_gross_expsoure_ts,
            'last_nonzero_gross_exposure_timestamp': last_nonzero_gross_expsoure_ts,
            'experiment_timeline_first': first_experiment_timeline_ts,
            'experiment_timeline_last': last_experiment_timeline_ts
        },
        name='date_range_meta'
    )
    return {'date_range_meta': date_range_meta}


def _align_weight_return_cost(
        weights: pd.Series, 
        panel: pd.DataFrame, 
        costs: pd.Series,
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """将收益、权重和成本按时间轴对齐。

    对齐口径为：收益实现时点 t 对应决策时点 t-1 的权重与成本
    （方案 §9.2 / §15.4）。决策时点为 t1..t_{N-1}，收益实现时点为
    t2..t_{N}；首期没有对应的上一期决策，因此从结果中剔除。

    Parameters
    ----------
    weights : pd.Series
        决策时点上的有效权重，Index[timestamp, product]。
    panel : pd.DataFrame
        研究主面板，Index[timestamp, product]，含 `true_return`。
    cost : pd.Series
        决策时点上的决策成本，Index[timestamp]。

    Returns
    -------
        tuple[pd.DataFrame, pd.Series, pd.Series]

        - aligned_df : pd.DataFrame
            收益实现时点上的对齐数据集，Index[timestamp, product]，
            columns 含 true_return、eligible、weight、cost。
        - weights_shifted : pd.Series
            对齐到收益实现时点的权重，Index[timestamp, product]。
        - costs_shifted : pd.Series
            对齐到收益实现时点的成本，Index[timestamp]。

    """
    assert isinstance(weights.index, pd.MultiIndex)
    assert weights.notna().all()
    assert panel.index.is_unique
    assert costs.index.is_monotonic_increasing

    # 将权重向后平移一期
    weights_shifted = weights.sort_index(level=['timestamp','product'])\
        .groupby(level='product').shift(1).rename('weight')
    
    # 成本：先补齐到 panel 的完整时间轴再向后平移一期，使最后一个
    # 收益实现时点也能取到 t_{N-2} 决策的成本（避免末端缺成本）。
    panel_timeline = pd.DatetimeIndex(
        panel.index.get_level_values('timestamp').drop_duplicates().sort_values())
    costs_shifted = costs.reindex(panel_timeline).shift(1).rename('cost')

    # 将“收益时间时点”的权重和收益率数据拼接，使用 inner concat，
    # 因为 panel 是 ResearchDataset.main_panel（索引包含所有时期），
    # 而权重的索引现在是所需的实验时间轴
    aligned_df = pd.concat([weights_shifted, panel], axis=1, join='inner')
    aligned_df['cost'] = aligned_df.index\
        .get_level_values('timestamp').map(costs_shifted)

    # 剔除第1期：其没有对应的上一期决策，不产生收益。
    first_ts: pd.Timestamp = aligned_df.index\
        .get_level_values('timestamp').drop_duplicates()[0]
    realization_mask = aligned_df.index\
        .get_level_values('timestamp') != first_ts
    aligned_df = aligned_df.loc[realization_mask]
    aligned_df = aligned_df.drop(columns=['signal'], errors='ignore')

    weights_shifted = aligned_df['weight']
    costs_shifted = aligned_df['cost']\
        .groupby(level='timestamp').first().rename('cost')

    return aligned_df, weights_shifted, costs_shifted


def compute_accounting_artifacts(
    cost: CostConfig,
    signal_values: pd.Series | None,
    weights: pd.Series,
    panel: pd.DataFrame,
    timeline: pd.DatetimeIndex | None,
    missing_return_policy: Literal['raise','default_to_zero_and_warning'] = \
        'default_to_zero_and_warning', 
    annualization_factor: int = 252,
    classification_df: pd.DataFrame | None = None,
    sector_attribution_col: str | None = None 
) -> AccountingArtifacts:
    """
    计算各实验结果统计量 artifacts 作为中间结果。
    
    Parameters
    ------
    cost: CostCofig
        成本配置，必传。
    signal_values: pd.Series or None
        信号值，用于收集日期范围元数据中首个和末个有效信号时点。
        当为None时，元数据的 `date_range_meta`中的 `first_signal_valid_timestamp`和
        `last_signal_valid_timestamp`会为 None。
    weights: pd.Series
        目标权重。注意：最后一个时点的权重仅作为“下一个收益实现时点”的
        占位（walk-forward 拼接时由下一 fold 使用），本身不构成一次可评价
        决策；因此 turnover、决策成本与暴露均基于去掉最后一期后的
        ``decision_weights`` 计算。
    panel: pd.DataFrame
        包含 'true_return' 列的 DataFrame。
    timeline: pd.DatatimeIndex or None
        实验时间轴，当为 None 时，元数据的 `date_range_meta` 中的 
        `experiment_timeline_first`和`experiment_timeline_last`会为None。
    ...
    
    """
    warnings_facts: list[str] = []
    metadata_facts: Mapping[str, Any] = {}

    # 最后一期权重只作为收益实现对齐的占位（见 _align_weight_return_cost），
    # 不参与 turnover / 成本 / 暴露统计，避免产生“期末虚构平仓成本”。
    if len(weights) > 0:
        last_timestamp = weights.index.get_level_values('timestamp').max()
        decision_weights = weights.loc[
            weights.index.get_level_values('timestamp') != last_timestamp]
    else:
        decision_weights = weights

    date_range_meta = _collect_date_range_metadata(
        signal_values=signal_values,
        target_weights=decision_weights,
        experiment_timeline=timeline
    )
    metadata_facts.update(date_range_meta)

    weight_changes, turnover, cost_ = compute_weight_changes_turnover_cost(
        decision_weights, cost_config=cost
    )
    # timeline alignment：收益实现时点 t 对应决策时点 t-1 的权重与成本
    aligned_df, weights_shifted, costs_shifted = \
        _align_weight_return_cost(weights, panel, cost_)

    contributions, warnings, metadata = compute_contribution(
        aligned_df, missing_return_policy=missing_return_policy)
    warnings_facts.extend(warnings)
    metadata_facts.update(metadata)

    portfolio_returns = compute_portfolio_returns(
    contributions=contributions, costs_shifted=costs_shifted
    )
    nav = compute_nav(
        gross_returns=portfolio_returns['gross_return'],
        net_returns=portfolio_returns['proxy_net_return']
    )
    exposure = compute_exposure(decision_weights, _ACTIVE_WEIGHT_THRESHOLD)
    attribution_prod = compute_attribution_product(
        contributions=contributions, weights_shifted=weights_shifted,
        active_weight_threshold=_ACTIVE_WEIGHT_THRESHOLD
    )
    attribution_direction = compute_attribution_direction(
        contributions=contributions,
        weights_shifted=weights_shifted
    )
    # 若有sector分类数据，计算sector attribution
    if classification_df is not None and sector_attribution_col is not None:
        attribution_sector = compute_attribution_sector(
            contributions=contributions,
            classification=classification_df,
            sector_col=sector_attribution_col
        )
    else:
        attribution_sector = None
    
    performance, warnings = compute_performance(
        gross_returns=portfolio_returns['gross_return'], 
        net_returns=portfolio_returns['proxy_net_return'],
        first_nonzero_gross_exposure_timestamp = \
            date_range_meta['date_range_meta']\
            .loc['first_nonzero_gross_exposure_timestamp'],
        annualization_factor=annualization_factor
    )
    warnings_facts.extend(warnings)

    return AccountingArtifacts(
        weight_changes=weight_changes, 
        turnover=turnover,
        decision_cost=cost_,
        product_contributions=contributions,
        portfolio_returns=portfolio_returns,
        nav=nav,
        exposures=exposure,
        risk=None,
        product_attribution=attribution_prod,
        direction_attribution=attribution_direction,
        sector_attribution=attribution_sector,
        performance=performance,
        status=None,
        warnings=tuple(warnings_facts),
        metadata=metadata_facts
    )


def build_global_timeline(panel: pd.DataFrame) -> pd.DatetimeIndex:
    """根据输入的 `panel` 构造时间轴，索引必须为 MultiIndex，
    必须包括 `timestamp` 层。""" # 注意，下面的实现目前不严谨：如果panel在某个日期，所有品种都没有数据，那么依然得不到完整的时间轴。真正的权威时间轴，要向交易日历索取。
    timeline = panel.index.get_level_values('timestamp')\
        .drop_duplicates().sort_values()
    return pd.to_datetime(timeline)

# -------------------------------------------------------------------


class DiagnosticPortfolioExperimentRunner:
    """
    诊断性组合实验运行器。

    将单列信号按指定的收获范式转换为连续研究权重，并在不引入订单、
    成交、保证金和账户状态的前提下，计算下一期研究收益、换手、成本、
    净值、暴露、风险和归因。

    Parameters
    ----------
    signal : DiagnosticSignal
        进入组合实验的单列信号。
    dataset : ResearchDataset
        因子研究统一数据集，提供主面板、真实收益和动态品种池。
    spec : DiagnosticPortfolioSpec
        本次组合实验的完整不可变配置。

    Methods
    -------
    run()
        执行一次完整组合实验并返回 DiagnosticPortfolioResult。

    """

    def __init__(self, signal: DiagnosticSignal, 
                 dataset: ResearchDataset, 
                 spec: DiagnosticPortfolioSpec
    ) :
        self._signal = signal
        self._dataset = dataset
        self._spec = spec

        # 这里 panel 的索引包含了 dataset.main_panel 和 signal 的时期并集(outer join 结果)
        # 包含 ture_return, eligible, signal 列
        self._panel = _align_inputs(self._signal, self._dataset) 

    def run_weight(
            self, 
            initial_weights: pd.Series | None = None
    ) -> WeightResult:
        warmup_timeline, experiment_timeline = _build_timeline(
            panel=self._panel, start=self._spec.start, end=self._spec.end,
            warmup_periods=_warmup_periods(spec=self._spec)
        )
        # 获取**实验时间轴以内**的品种
        products: list[str] = self._panel.loc[experiment_timeline].index\
            .get_level_values('product').unique().sort_values().tolist()

        rebalance_flags = _build_rebalance_schedule(
            experiment_timeline, self._spec.rebalance) 
        # 保留最后一个时点作为决策时点，但并不实现收益
        assert len(experiment_timeline) == len(rebalance_flags) 

        # 一次性把 ragged long panel 展开成 (timestamp, product) 矩阵，
        # 使主循环内只需按行做 numpy 切片，不产生任何 pandas 索引开销。
        # 分为实验和暖机两部分
        experiment_arrays = _build_panel_arrays(
            panel=self._panel, timeline=experiment_timeline, products=products)
        n_decisions = experiment_arrays.n_timestamps
        warmup_arrays = _build_panel_arrays(
            panel=self._panel, timeline=warmup_timeline, products=products
        )

        # 预构造目标权重矩阵
        weights_matrix = np.empty(
            (n_decisions, experiment_arrays.n_products), dtype=float)
        ledger = DecisionLedger() # 内部记账器（警告+元数据）

        # 启动权重状态机
        machine = self._start_machine(
            products=products, initial_weights=initial_weights
        )
        # 暖机期（部分收获范式，例如 market_rank_ls 没有暖机期，即
        # warmup_timeline 为空)
        for i, timestamp in enumerate(warmup_timeline):
            machine.warm(
                ret=warmup_arrays.true_return[i],
                timestamp=timestamp
            )
        # 实验期
        for i, timestamp in enumerate(experiment_timeline):
            rebalance: bool = bool(rebalance_flags.iat[i])
            current_weights = machine.update(
                rebalance=rebalance,
                eligible=experiment_arrays.eligible[i],
                signal=experiment_arrays.signal[i],
                ret=experiment_arrays.true_return[i],
                timestamp=timestamp,
            )
            weights_matrix[i] = current_weights.weights
            # 只记账警告与元数据；权重已进矩阵，无需逐期留 Series
            ledger.append_warnings(current_weights.warnings,
                                   timestamp=timestamp)
            ledger.append_meta(current_weights.metadata, timestamp=timestamp)

        weights = _build_weights_series(
            weights_matrix, experiment_arrays.timestamps, experiment_arrays.products)
        warnings_ledger = ledger.warnings
        metadata_ledger = ledger.metadata

        return WeightResult(
            spec=self._spec,
            warmup_timeline=warmup_timeline,
            experiment_timeline=experiment_timeline,
            target_weights=weights,
            rebalance_flags=rebalance_flags,
            signal_name=self._signal.name,
            warnings=warnings_ledger,
            metadata=metadata_ledger
        )

    def run(self, ) -> DiagnosticPortfolioResult:
        weight_result = self.run_weight()
        rebalance_flags = weight_result.rebalance_flags.iloc[:-1]
        # 最后一期权重是 walk-forward 衔接下一 fold 的占位，不进入单 fold 的
        # 目标权重、turnover 与暴露统计。
        last_timestamp = weight_result.target_weights.index\
            .get_level_values('timestamp').max()
        target_weights = weight_result.target_weights.loc[
            weight_result.target_weights.index.get_level_values('timestamp')
            != last_timestamp]

        artifacts = compute_accounting_artifacts(
            cost=self._spec.cost,
            signal_values=self._signal.values,
            weights=weight_result.target_weights, 
            panel=self._panel, 
            timeline=weight_result.experiment_timeline,
            missing_return_policy=self._spec.missing_return_policy,
            annualization_factor=self._spec.annualization_factor,
            classification_df=self._dataset.auxiliary.get('classification') \
                if isinstance(self._dataset.auxiliary, Mapping) else None,
            sector_attribution_col=self._spec.sector_attribution_col
        )

        return self._build_result(
            target_weights=target_weights,
            rebalance_flags=rebalance_flags,
            artifacts=artifacts,
            warnings_ledger=weight_result.warnings,
            metadata_ledger=weight_result.metadata,
        )

    def _build_result(
            self, 
            target_weights: pd.Series,
            rebalance_flags: pd.Series,
            artifacts: AccountingArtifacts,
            warnings_ledger: tuple[str,...],
            metadata_ledger: Mapping[str, Any],
    ) -> DiagnosticPortfolioResult:
        """
        工厂函数：组装目标权重、再平衡flags、实验结果的artifacts
        （accounting阶段的警告和元数据）、记录册上的警告和元数据、
        日期范围元数据到实验结果类返回。
        """
        artifacts_dict = asdict(artifacts)
        warnings_artifacts: tuple[str] = artifacts_dict.pop('warnings', ()) # pyright: ignore[reportAssignmentType]
        metadata_artifacts: Mapping[str, Any] = artifacts_dict.pop('metadata', {})
        
        warnings_for_result = tuple([*warnings_ledger, *warnings_artifacts])
        metadata_for_result = {
            **dict(metadata_ledger), **dict(metadata_artifacts)
        }
        
        return DiagnosticPortfolioResult(
            signal_name=self._signal.name,
            spec=self._spec,
            target_weights=target_weights,
            rebalance_flags=rebalance_flags,
            **artifacts_dict, # 此时不包含 warnings和metadata 两个keys
            warnings=warnings_for_result,
            metadata=metadata_for_result
        )


    def _start_machine(
        self, 
        products: list[str],
        initial_weights: pd.Series | None = None
    ) -> WeightStateMachine:
        """"""
        if self._spec.harvest_profile.name == 'market_rank_ls':
            return MarketRankLSWeightStateMachine(
                spec=self._spec,
                products=products,
                initial_weights=initial_weights
            )
        elif self._spec.harvest_profile.name in (
            'ts_inv_vol_gross_one', 'ts_inv_vol_target_vol'
        ):
            return TSInverseVolatilityWeightMachine(
                spec=self._spec,
                products=products,
                initial_weights=initial_weights
            )
        raise ValueError(
            f'HarvestProfile :{self._spec.harvest_profile.name} \
            目前无对应的权重状态机。'
        )


# ===========================================
# inline smoke test
# ===========================================
if __name__ == '__main__':
    from factors import presets
    from datetime import date
    from dataclasses import replace
    from factors.diagnostic_portfolio.models import DiagnosticSignal

    facade = presets.make_facade()
    all_products: list = facade.rule_query.get_product_universe() # pyright: ignore[reportAssignmentType]
    products = all_products[:10]

    dataset_start = date(2014, 5, 1)
    dataset_end = date(2018, 3, 15)
    dataset = presets.build_dataset(
        products=products,
        start_date=dataset_start,
        end_date=dataset_end)
    start = date(2015, 5, 1)
    end = date(2018, 3, 10)
    spec = replace(presets.tstv_base_spec, start=start, end=end)

    rng = np.random.default_rng(42)
    signal_values=pd.Series(
        rng.standard_normal(len(dataset.main_panel)),
        index=dataset.main_panel.index
    )
    signal = DiagnosticSignal(
        name='test', values=signal_values,
        source_stage='raw', factor_name='test', 
        recipe={}
    )
    runner = DiagnosticPortfolioExperimentRunner(
        signal=signal, dataset=dataset, spec=spec
    )
    result = runner.run()

    # ---------------------# 
    # ----------------------------------------------------------
    # test build_timeline
    # dt_range_A = pd.bdate_range('2025-01-05','2025-03-08')
    # dt_range_B = pd.bdate_range('2025-01-05','2025-03-10')
    # dt_range_C = pd.bdate_range('2025-01-07','2025-03-15')
    # print(dt_range_A)
    # main_panel = pd.DataFrame( # products=A, B, C, A from 1-5 to 1-8, B from 1-5 to 1-10, C from 1-7 to 1-10
    #     {
    #         'timestamp':[*dt_range_A, *dt_range_B, *dt_range_C],
    #         'product': ['A']* len(dt_range_A) + ['B']*len(dt_range_B) + ['C']*len(dt_range_C),
    #         'True_Return': np.random.randn(len(dt_range_A)+len(dt_range_B)+len(dt_range_C))
    #     }
    # ).set_index(['timestamp', 'product'])
    # start = date(2025, 1, 11)
    # end = date(2025, 3, 5)
    # warmup_periods = 20
    # warmup_timeline, experiment_timeline = build_global_timeline(main_panel, start, end, warmup_periods)
    # print(f'warmup_timeline :{warmup_timeline}')
    # print(f'experiment_timeline: {experiment_timeline}')