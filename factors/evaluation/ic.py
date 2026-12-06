"""IC, RankIC 和相关统计量。"""
from __future__ import annotations

from typing import Literal, Any
from dataclasses import dataclass
from math import ceil
import pandas as pd
import numpy as np
import statsmodels.api as sm
from arch.bootstrap import \
    CircularBlockBootstrap as cb_bootstrap
import warnings

@dataclass(frozen=True)
class ICSummary:
    n_valid: int
    mean: float
    std: float
    positive_ratio: float

@dataclass(frozen=True)
class NeweyWestMeanTestResults:
    max_lags: int
    mean: float
    standard_error: float
    t_stat: float
    p_value: float
    n_obs: int

@dataclass(frozen=True)
class BootstrapConfidenceIntervals:
    block_size: int
    seed: int
    reps: int
    confidence_level: float
    confidence_intervals: tuple[float, float]

@dataclass(frozen=True)
class CSICEvaluationResults:
    rank: bool
    group_metadata: pd.DataFrame
    ic: pd.Series
    ic_summary: ICSummary
    icir: float
    icir_annual: float
    newey_mean_test_results: NeweyWestMeanTestResults | None
    bootstrap_confidence_intervals: BootstrapConfidenceIntervals | None

@dataclass(frozen=True)
class TSICEvaluationResults:
    rank: bool
    group_metadata: pd.DataFrame
    ic: pd.Series
    ic_summary: ICSummary



def _select_group_arrays(
        group: pd.DataFrame,
        min_observations: int,
        nan_policy: Literal['strict', 'drop'],
) -> tuple[
        np.ndarray | None, np.ndarray | None,
        int, int | None, int | None, int | None]:
    """从单个评价单元中筛选合格样本，返回 numpy 视图而非 pandas 子集。

    这是 ``common.py::select_group_sample`` 在 IC 评估路径上的等价实现，
    语义（品种池、nan_policy、min_observations、single value 的判定顺序与
    invalid_code）保持一致，但组内不再创建 DataFrame 子集，以避免逐组
    ``.loc`` / ``.dropna`` / ``.isna`` 的高额固定开销。

    返回 ``(valid_factor, valid_label, n_eligible, n_valid, n_dropped,
    invalid_code)``；仅当 ``invalid_code`` 为 None 时前两项非空。
    """
    universe = group['universe'].to_numpy(dtype=bool)
    factor = group['factor'].to_numpy(dtype='float64', na_value=np.nan)
    label = group['label'].to_numpy(dtype='float64', na_value=np.nan)

    # 1. 品种池
    n_eligible = int(universe.sum())
    if n_eligible == 0:
        return None, None, 0, None, None, 9

    # 2. 缺失值策略
    if nan_policy == 'strict':
        valid_factor = factor[universe]
        valid_label = label[universe]
        if np.isnan(valid_factor).any() or np.isnan(valid_label).any():
            return None, None, n_eligible, None, None, 1
        n_valid = n_eligible
        n_dropped = None
    else:  # nan_policy == 'drop'
        mask = universe & ~np.isnan(factor) & ~np.isnan(label)
        valid_factor = factor[mask]
        valid_label = label[mask]
        n_valid = int(valid_factor.size)
        n_dropped = n_eligible - n_valid

    # 3. 有效样本数门槛
    if n_valid < min_observations:
        return None, None, n_eligible, n_valid, n_dropped, 3

    # 4. single value 检查（valid 样本中不含缺失值，np.unique 等价于
    #    Series.nunique(dropna=True)）
    if np.unique(valid_factor).size == 1:
        return None, None, n_eligible, n_valid, n_dropped, 4
    if np.unique(valid_label).size == 1:
        return None, None, n_eligible, n_valid, n_dropped, 5

    return valid_factor, valid_label, n_eligible, n_valid, n_dropped, None

def _prepare_group_samples(
        df: pd.DataFrame,
        by: Literal['timestamp', 'product'],
        min_observations: int,
        nan_policy: Literal['strict', 'drop'],
) -> tuple[
        list[np.ndarray | None],
        list[np.ndarray | None],
        pd.DataFrame]:
    """单遍完成分组筛选，供 IC 与 RankIC 共享。

    返回 ``(valid_factors, valid_labels, group_metadata)``：前两者与
    分组顺序一一对应，无效组为 None；``group_metadata`` 的索引为分组键。
    """
    if not pd.api.types.is_bool_dtype(df['universe'].dtype):
        raise TypeError("universe 必须是布尔列。")
    if df['universe'].isna().any():
        raise ValueError("universe 不能包含缺失值。")

    groups = df.groupby(level=by, sort=True)
    keys = groups.size().index
    n_groups = len(keys)

    valid_factors: list[np.ndarray | None] = [None] * n_groups
    valid_labels: list[np.ndarray | None] = [None] * n_groups
    n_eligible = np.empty(n_groups, dtype=float)
    n_valid = np.empty(n_groups, dtype=float)
    n_dropped = np.empty(n_groups, dtype=float)
    invalid_code = np.empty(n_groups, dtype=float)

    for i, (_, group) in enumerate(groups):
        factor, label, n_elig, n_val, n_drop, code = _select_group_arrays(
            group, min_observations, nan_policy)
        n_eligible[i] = n_elig
        n_valid[i] = np.nan if n_val is None else n_val
        n_dropped[i] = np.nan if n_drop is None else n_drop
        invalid_code[i] = np.nan if code is None else code
        if code is None:
            valid_factors[i] = factor
            valid_labels[i] = label

    group_metadata = pd.DataFrame(
        {
            'n_eligible': n_eligible,
            'n_valid': n_valid,
            'n_dropped': n_dropped,
            'invalid_code': invalid_code,
        },
        index=keys,
    )
    return valid_factors, valid_labels, group_metadata

def _ic_from_arrays(
        factor: np.ndarray,
        label: np.ndarray,
        rank: bool
) -> float:
    """对单个有效组计算 IC 或 RankIC（组内无缺失值）。"""
    if rank:
        factor = pd.Series(factor).rank().to_numpy(dtype=float)
        label = pd.Series(label).rank().to_numpy(dtype=float)
    factor = factor - factor.mean()
    label = label - label.mean()
    denominator = np.sqrt(
        (factor ** 2).sum() * (label ** 2).sum())
    if denominator == 0:
        return np.nan
    return float((factor * label).sum() / denominator)

def _ic_series(
        valid_factors: list[np.ndarray | None],
        valid_labels: list[np.ndarray | None],
        rank: bool,
        index: pd.Index,
) -> pd.Series:
    """按分组顺序计算 IC 序列，无效组为 NaN。"""
    values = np.full(len(index), np.nan, dtype=float)
    for i, (factor, label) in enumerate(
            zip(valid_factors, valid_labels)):
        if factor is not None:
            assert label is not None
            values[i] = _ic_from_arrays(factor, label, rank)
    return pd.Series(values, index=index)

def _icir(
        valid_ic: pd.Series,
        annual: bool,
        annualization_factor: int | None = None,
        adjust_method: Literal[
            'triangle_ACF', 'se_HAC'] | None = None,
        h: int | None = None,
        se_HAC: float | None = None,
    ) -> float:
    if adjust_method not in {
        'triangle_ACF', 'se_HAC', None}:
        raise ValueError(f'非法 adjust_method: {adjust_method}。')
    assert not valid_ic.isna().any()
    mean = valid_ic.mean()
    std = valid_ic.std()
    icir = mean / std if std > 0 else np.nan
    if not annual:
        return icir
    else: # annualize=True
        assert annualization_factor is not None
        if adjust_method is None:
            return icir * np.sqrt(annualization_factor)
        if adjust_method == 'triangle_ACF':
            assert h is not None
            return icir * np.sqrt(annualization_factor/h)
        else: # adjust_method = se_HAC
            assert se_HAC is not None
            return mean / se_HAC  \
                * np.sqrt(annualization_factor/len(valid_ic))

def _summarize(
        ic: pd.Series,
    )-> ICSummary:
    valid_ic = ic.dropna()
    n_valid = len(valid_ic)
    mean = valid_ic.mean() if n_valid > 0 else np.nan
    std = valid_ic.std(ddof=1) if n_valid > 1 else np.nan
    positive_ratio = (valid_ic > 0).mean() \
    if n_valid > 0 else np.nan
    return ICSummary(
        n_valid = n_valid,
        mean = mean,
        std = std,
        positive_ratio = positive_ratio
    )

def _newey_west_mean_test(
        valid_ic: pd.Series, # values of ic
        max_lags: int
) -> NeweyWestMeanTestResults:
    """
    IC均值检验。 H0: mean(IC) = 0.
    Use Newey-West HAC standard error.
    """
    sample = valid_ic.to_numpy(dtype=float)
    if max_lags < 0 or max_lags > sample.size-2:
        raise ValueError(f'max_lags 必须满足\
        0 <= max_lags < 合格样本数-2, 此处合格样本数\
        为 {sample.size}, max_lags 为 {max_lags}。')
    
    ones = np.ones((sample.size, 1), dtype=float)
    res = sm.OLS(sample, ones).fit(
        cov_type='HAC',
        cov_kwds={
            'maxlags': max_lags,
            'use_correction': True
        }
    )
    return NeweyWestMeanTestResults(
        max_lags = max_lags,
        mean = res.params[0],
        standard_error = res.bse[0],
        t_stat = res.tvalues[0],
        p_value = res.pvalues[0],
        n_obs = int(sample.size)
    )

def _bootstrap_ci(
        valid_ic: pd.Series,
        block_size: int,
        seed: int,
        reps: int,
        confidence_level: float 
) -> BootstrapConfidenceIntervals:
    """用 circular block bootstrap 估计 IC 的置信区间。"""
    sample = valid_ic.to_numpy(dtype=float)

    if not (1 <= block_size <= sample.size):
        raise ValueError(f"block_size must be between 1 and {sample.size}, got {block_size}")
    if reps <= 0:
        raise ValueError(f"reps must be positive, got {reps}")
    if not (0 <= confidence_level <= 1):
        raise ValueError(f"confidence_level must be in [0, 1], got {confidence_level}")

    bs = cb_bootstrap(block_size, sample, seed=seed)
    bootstrap_means = bs.apply(
        lambda s: s.mean(), reps=reps
    )
    alpha = 1.0 - confidence_level
    lower, upper = np.quantile(
        bootstrap_means,
        [alpha / 2.0, 1.0 - alpha / 2.0],
    )
    return BootstrapConfidenceIntervals(
        block_size = block_size,
        seed = seed,
        reps = reps,
        confidence_level = confidence_level,
        confidence_intervals = (lower, upper)
    )

def _cs_ic_details(
        rank: bool,
        df: pd.DataFrame,
        label_horizon: int,
        min_observations: int,
        annualization_factor: int,
        adjust_method: Literal[
            'triangle_ACF', 'se_HAC'] | None = None,
        nan_policy: Literal['strict', 'drop'] = 'drop',
        nw_max_lags: int | None = None,
        bs_block_size: int | None = None,
        bs_seed: int = 42,
        bs_reps: int = 500,
        bs_confidence_level: float = 0.95,
        prepared: tuple[
            list[np.ndarray | None],
            list[np.ndarray | None],
            pd.DataFrame] | None = None,
) -> CSICEvaluationResults:
    # 1. 根据 nan_policy 和 min_observations 挑选每组数据
    #    （prepared 由 ic_details 传入，让 IC 与 RankIC 共享同一遍筛选）
    if prepared is None:
        prepared = _prepare_group_samples(
            df, 'timestamp', min_observations, nan_policy)
    valid_factors, valid_labels, group_meta = prepared
    # 两个 rank 结果共享筛选结果，但分组元数据各自持有副本，避免外部
    # 修改一个结果时影响另一个结果。
    group_meta = group_meta.copy()

    # 2. 计算 IC 或 RankIC
    ic = _ic_series(valid_factors, valid_labels, rank, group_meta.index)

    # 3. 汇总统计
    ic_summary = _summarize(ic)

    # 4. 均值检验 + circular block bootstrap 置信区间
    ic_valid = ic.dropna()

    if nw_max_lags is None:
        nw_max_lags = label_horizon - 1  # 采用默认，L=h-1
    nw_max_lags = min(
        nw_max_lags, len(ic_valid)-2)  # clamp到理论上限
    def get_block_size(n_obs: int):
        size = max(label_horizon,
                    ceil(n_obs ** (1 / 3)))
        size = min(size, n_obs)
        return size
    
    if ic_valid.size < 2: # 全空或为1。全空无法执行。为1时，nw_max_lags会小于0，且bootstrap 区间无意义。
        ic_mean_test_res = None
        bs_ci = None
    else:        
        # 均值检验
        ic_mean_test_res = _newey_west_mean_test(
                ic_valid, nw_max_lags)
        # cbs置信区间
        size_cs = get_block_size(ic_valid.size) \
            if bs_block_size is None else bs_block_size
        bs_ci = _bootstrap_ci(
            valid_ic=ic_valid,
            block_size=size_cs,
            seed=bs_seed,
            reps=bs_reps,
            confidence_level=bs_confidence_level
        )       

    # 5. ICIR
    icir = _icir(valid_ic=ic_valid, annual=False)

    if adjust_method in {'triangle_ACF', None}:
        icir_annual = _icir(
            valid_ic=ic_valid,
            annual=True,
            annualization_factor=annualization_factor,
            adjust_method=adjust_method,
            h=label_horizon
        )
    else:
        if ic_mean_test_res is not None:
            se_HAC = ic_mean_test_res.standard_error
            icir_annual = _icir(
                valid_ic=ic_valid,
                annual=True,
                annualization_factor=annualization_factor,
                adjust_method=adjust_method,
                se_HAC=se_HAC
            )
        else:
            icir_annual = np.nan

    return CSICEvaluationResults(
        rank=rank,
        group_metadata= group_meta,
        ic = ic,
        ic_summary= ic_summary,
        icir = icir, 
        icir_annual = icir_annual,
        newey_mean_test_results = ic_mean_test_res,
        bootstrap_confidence_intervals = bs_ci
    )

def _ts_ic_details(
        rank: bool,
        df: pd.DataFrame,
        min_observations: int,
        nan_policy: Literal['strict', 'drop'] = 'drop',
        prepared: tuple[
            list[np.ndarray | None],
            list[np.ndarray | None],
            pd.DataFrame] | None = None,
) -> TSICEvaluationResults:
    if prepared is None:
        prepared = _prepare_group_samples(
            df, 'product', min_observations, nan_policy)
    valid_factors, valid_labels, group_meta = prepared
    group_meta = group_meta.copy()

    ic = _ic_series(valid_factors, valid_labels, rank, group_meta.index)

    ic_summary = _summarize(ic)

    return TSICEvaluationResults(
        rank = rank,
        group_metadata = group_meta,
        ic = ic,
        ic_summary= ic_summary
    )

def ic_details(
        df: pd.DataFrame,
        mode: Literal['cross_sectional', 'time_series'],
        label_horizon: int,
        min_observations: int,
        annualization_factor: int = 252,
        adjust_method: Literal[
            'triangle_ACF', 'se_HAC'] | None = None,
        nan_policy: Literal['strict', 'drop'] = 'drop',
        nw_max_lags: int | None = None,
        bs_block_size: int | None = None,
        bs_seed: int = 42,
        bs_reps: int = 500,
        bs_confidence_level: float = 0.95
) -> tuple[CSICEvaluationResults, CSICEvaluationResults] \
    | tuple[TSICEvaluationResults, TSICEvaluationResults]: 
    """计算截面（cross_sectional）或时序（time_series）模式下的 IC 与 RankIC
    评估结果。

    对每个分组（截面模式下为每个时间截面，时序模式下为每个品种），先依据品种池
    与缺失值策略筛选合格样本，再计算该组的 Pearson IC（rank=False）或 RankIC
    （rank=True），最后产出汇总统计、ICIR、年化 ICIR、Newey-West IC 均值检验
    与 circular block bootstrap 置信区间。均值检验、置信区间与年化 ICIR 仅
    在截面模式下计算，时序模式只输出分组元数据、IC 序列与汇总统计。

    Parameters
    ----------
    df : pd.DataFrame
        因子评估数据。MultiIndex 索引须包含 ``timestamp`` 与 ``product`` 两个
        层级；数据列须包含 ``factor``（因子值）、``label``（标签，通常为
        label_horizon 期前瞻收益）与 ``universe``（布尔型品种池标记）。
    mode : {'cross_sectional', 'time_series'}
        计算模式。cross_sectional 按时间截面计算各品种在截面上的相关性；
        time_series 按品种计算其因子与标签在整个历史区间上的相关性。
    label_horizon : int
        标签的前瞻期数，必须为大于等于 1 的整数。用于 Newey-West 检验默认滞后
        阶数（label_horizon - 1）、bootstrap 默认块长，以及 triangle_ACF 方法
        下 ICIR 年化的重叠矫正。该参数仅在 cross_sectional 模式下生效。
    min_observations : int
        判定分组有效所需的最小样本数，必须大于等于 2。
    annualization_factor : int
        年化因子，即一年内包含的期数（如日频数据取 252），必须大于 0。仅在
        cross_sectional 模式下用于 ICIR 年化。
    adjust_method : {'triangle_ACF', 'se_HAC', None}, optional
        ICIR 年化的重叠矫正方法，仅在 cross_sectional 模式下生效。None 表示
        不做矫正，直接乘以 sqrt(annualization_factor)；'triangle_ACF' 假设
        重叠标签使 IC 自相关呈三角衰减（近似 MA(h-1)），按
        sqrt(annualization_factor / label_horizon) 收缩；'se_HAC' 用
        Newey-West 标准误替换样本标准差，并按 sqrt(annualization_factor /
        有效样本数) 缩放。默认 None。
    nan_policy : {'strict', 'drop'}, optional
        缺失值处理策略。strict 表示分组内任一 factor/label 缺失即整组判为无效
        （invalid_code=1）；drop 表示剔除缺失样本后再判断是否达到
        min_observations。默认 'drop'。
    nw_max_lags : int, optional
        Newey-West 均值检验的滞后阶数。默认取 label_horizon - 1，并自动收敛到
        有效样本数减 2 以内。仅 cross_sectional 模式生效。
    bs_block_size : int, optional
        bootstrap 块长。默认取 max(label_horizon, 有效样本数 ** (1/3))，
        并收敛到有效样本数以内。仅 cross_sectional 模式生效。
    bs_seed : int, optional
        bootstrap 随机种子，保证结果可复现。默认 42。
    bs_reps : int, optional
        bootstrap 重采样次数。默认 500。
    bs_confidence_level : float, optional
        bootstrap 置信区间的置信水平，取值须位于 [0, 1]。默认 0.95。

    Returns
    -------
    tuple[CSICEvaluationResults, CSICEvaluationResults] 或
    tuple[TSICEvaluationResults, TSICEvaluationResults]
        元组首个元素为 IC（rank=False）的评估结果，第二个为 RankIC
        （rank=True）的评估结果，各元素内的 ``rank`` 字段亦标识自身种类。
        截面模式返回两个 CSICEvaluationResults，字段包括分组元数据
        （group_metadata）、IC 序列（ic）、汇总统计（ic_summary）、ICIR
        （icir）、年化 ICIR（icir_annual）、Newey-West 均值检验结果
        （newey_mean_test_results）与 bootstrap 置信区间
        （bootstrap_confidence_intervals）；样本不足时后两者为 None。
        时序模式返回两个 TSICEvaluationResults，仅含分组元数据（group_metadata）、
        IC 序列（ic）与汇总统计（ic_summary）。字段定义见各数据类。
    """
    if mode not in {'cross_sectional','time_series'}:
        raise ValueError(f'mode 必须为 cross_sectional 或 time_series, 现在为 {mode}。')
    if nan_policy not in {"drop", "strict"}:
            raise ValueError(f"不支持的 nan_policy: {nan_policy}")
    if min_observations < 2:
        raise ValueError(f'min_observations 必须大于等于2，现在为 {min_observations}')
    if adjust_method not in {'triangle_ACF', 'se_HAC', None}:
        raise ValueError(f'非法的 adjust_method: {adjust_method}。')
    if label_horizon < 1:
        raise ValueError(f'非法的 label_horizon: {label_horizon}。')
    if annualization_factor <=0 :
        raise ValueError(f'非法的 annualization_factor: {annualization_factor}。')

    results = []
    if mode == 'cross_sectional':
        # 筛选与分组元数据只算一遍，供 IC / RankIC 共用
        prepared = _prepare_group_samples(
            df, 'timestamp', min_observations, nan_policy)
        for rank in [False, True]:
            res = _cs_ic_details(
            rank=rank,
            df=df,
            label_horizon=label_horizon,
            min_observations=min_observations,
            annualization_factor=annualization_factor,
            adjust_method=adjust_method,
            nan_policy=nan_policy,
            nw_max_lags=nw_max_lags,
            bs_block_size=bs_block_size,
            bs_seed=bs_seed,
            bs_reps=bs_reps,
            bs_confidence_level=bs_confidence_level,
            prepared=prepared
        )
            results.append(res)
    else: # mode = 'time_series' 
        prepared = _prepare_group_samples(
            df, 'product', min_observations, nan_policy)
        for rank in [False, True]:
            res = _ts_ic_details(
                rank=rank,
                df=df, 
                min_observations=min_observations,
                nan_policy=nan_policy,
                prepared=prepared
            )
            results.append(res)
    return results[0], results[1]

#===========================================================================
# 2026-11：
# 原有 IC 计算性能拉胯，主要是不断地做 groupby apply/transform
# 操作非常耗时。我选择了保留完整检验入口、另写向量化版本支持参数扫描。
#
# 2026-12：
# 完整入口（ic_details）已做了针对性优化：分组筛选只做一遍、供 IC 与
# RankIC 共用；组内改在 numpy 视图上完成品种池 / 缺失值 / 单值检查，
# 不再逐组创建 DataFrame 子集。语义与 select_group_sample 保持一致，
# 见 tests/factors/evaluation/test_ic_details.py。
#===========================================================================

def fast_cs_ic_matrix_input(
        fmat: np.ndarray,
        lmat: np.ndarray, 
        rank: bool = False,
) -> np.ndarray:
    """
    截面 Pearson 或 Rank IC，向量化版本，仅接收矩阵输入。默认计算 Pearson IC。

    `fmat`, `lmat` 必须为 n*k 的矩阵，其中 n 为时间期数(`timestamp`)，k 为品种数(`product`)。
    
    两者 shape 必须相等，且**必须已应用品种池准入，将池外的置为 NaN**。
    
    """
    assert fmat.shape == lmat.shape

    if rank:
        _fmat = fmat.argsort(axis=1).argsort(axis=1)
        fmat = np.where(np.isnan(fmat), np.nan, _fmat)
        _lmat = lmat.argsort(axis=1).argsort(axis=1)
        lmat = np.where(np.isnan(lmat), np.nan, _lmat)
    
    # 将对方是 NaN 的地方置 NaN，避免后续进入 mean 的计算
    fmat = np.where(np.isnan(lmat), np.nan, fmat)
    lmat = np.where(np.isnan(fmat), np.nan, lmat)

    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message='Mean of empty slice', 
                                category=RuntimeWarning)
        fmat_centered = fmat - np.nanmean(fmat, axis=1, keepdims=True)
        lmat_centered = lmat - np.nanmean(lmat, axis=1, keepdims=True)

    # 分子: \sum_{i=1}^n (x_i - x_mean)*(y_i - y_mean)，
    # 分母： sqrt( \sum_{i=1}^n [ ((x_i - x_mean)**2 ) * ( (y_i - y_mean)**2) ] )
    numerator = np.nansum(fmat_centered * lmat_centered, axis=1)
    denominator = np.sqrt(
        np.nansum(fmat_centered**2, axis=1) * np.nansum(lmat_centered**2, axis=1)
    )
    denominator = np.where(denominator==0, np.nan, denominator) # avoid devision of 0
    return numerator / denominator
    

def fast_cs_ic(
        factor: pd.Series | pd.DataFrame, 
        label: pd.Series | pd.DataFrame, 
        eligible: pd.Series | pd.DataFrame, 
        rank: bool = False) -> pd.Series:
    """
    截面 Pearson 或 Rank IC， 向量化版本。

    `factor`, `label`, `eligible` 必须同时为 Series，或同时为 DataFrame。

    Parameters
    ------
    factor: Series or DataFrame
        因子值。
    label: Series or DataFrame
        标签值。
    eligible: Series or DataFrame
        品种池准入。
    rank: bool, default False
        是否计算 Rank IC，默认计算 Pearson IC。
    
    Returns
    ------
    pd.Series
        IC值序列，Index[timestamp]。索引为 `factor`和`label` 的索引的 timestamp 层交集。

    Notes
    ------
    - rank 实现为 chain twice numpy argsort。因此 rank 结果从 0 开始，并且相同取值按照出现
    次序排名（类似 pandas 的 rank 方法， `method='first'`）。例如 [1,2, nan, 2,3] 排序结果为 
    [0, 1, nan, 2, 3]。另外，注意 pandas 的 rank()是默认从 1 开始。
    """
    if isinstance(factor, pd.Series):
        assert isinstance(label, pd.Series) and isinstance(eligible, pd.Series)
        factor = factor[eligible].unstack(level='product')
        label = label[eligible].unstack(level='product')
    else:
        assert isinstance(label, pd.DataFrame) and isinstance(eligible, pd.DataFrame)
        factor = factor[eligible]
        label = label[eligible]

    joint_idx = factor.index.intersection(label.index)
    fmat = factor.reindex(joint_idx).to_numpy().astype('float')
    lmat = label.reindex(joint_idx).to_numpy().astype('float')

    ic_arr = fast_cs_ic_matrix_input(fmat, lmat, rank)
    return pd.Series(ic_arr, index=joint_idx)
