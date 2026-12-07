"""市场跟踪：截至观察日的指标、标准风格组合与低体积绘图。"""
from __future__ import annotations

from contextlib import redirect_stdout
from dataclasses import dataclass, replace
import io
import logging
import warnings

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.ticker import PercentFormatter
import numpy as np
import pandas as pd

from factors import presets
from factors.common import rolling_volatility
from factors.diagnostic_portfolio import DiagnosticPortfolioExperimentRunner
from factors.diagnostic_portfolio.experiment import AccountingArtifacts, compute_accounting_artifacts
from factors.diagnostic_portfolio.models import DiagnosticSignal, RebalanceConfig, RiskConfig
from factors.library.basic import MomentumFactor, RollYieldFactor
from factors.models import DataRequirement, ResearchDataset

ASSETS = ('商品', '股指', '国债')
VARIANTS = ('连续', '方向')
SECTORS = {
    'precious_metals': '贵金属', 'base_metals': '有色', 'newenergy_metals': '新能源金属',
    'energy': '能源', 'chemicals': '化工', 'steel_products': '钢材', 'furnace_burden': '炉料',
    'ferroalloy': '铁合金', 'oilseeds_oils': '油脂油料', 'grains': '谷物', 'softs': '软商品',
    'livestock': '养殖', 'forest': '林产品', 'stock_index': '股指', 'treasury': '国债',
    'freight_index': '航运',
}


@dataclass(frozen=True)
class TrackingConfig:
    """专题唯一配置；报告更新频率与基准调仓频率无关。"""
    history_start: str = '2015-01-01'
    asof_date: str | None = None
    display_years: int = 2
    recent_windows: tuple[int, ...] = (10, 20, 60)
    contribution_window: int = 20
    momentum_windows: tuple[int, ...] = (20, 60, 120)
    vol_window: int = 60
    vol_min_periods: int = 40
    cost_rate: float = 3e-4
    benchmark_excluded_products: tuple[str, ...] = ('SF',)
    figure_dpi: int = 75
    receipt_products: tuple[str, ...] = ('CU', 'AL', 'RB', 'M', 'Y', 'RU')

    def __post_init__(self):
        if self.cutoff < pd.Timestamp(self.history_start):
            raise ValueError('观察截止日期不得早于历史起点。')
        if self.display_years < 1 or self.contribution_window < 1:
            raise ValueError('展示年数与贡献窗口必须为正整数。')
        if not 2 <= self.vol_min_periods <= self.vol_window:
            raise ValueError('波动率最少样本数应在2与窗口长度之间。')
        if 60 not in self.momentum_windows:
            raise ValueError('动量窗口需包含60日，作为固定的截面对照。')
        if any(n < 1 for n in (*self.recent_windows, *self.momentum_windows)):
            raise ValueError('收益和动量窗口必须为正整数。')
        if self.cost_rate < 0 or not 1 <= self.figure_dpi <= 100:
            raise ValueError('成本率不得为负，图片DPI须在1至100之间。')

    @property
    def cutoff(self):
        """使用上海日期；None不承诺本地数据已更新。"""
        value = self.asof_date or pd.Timestamp.now(tz='Asia/Shanghai').date()
        return pd.Timestamp(value).normalize()


@dataclass
class BenchmarkRun:
    """运行器全部决策权重和既有记账产物，不另算收益。"""
    name: str
    asset: str
    family: str
    variant: str
    lookback: int | None
    signal: pd.Series
    weights: pd.DataFrame
    artifacts: AccountingArtifacts
    warnings: tuple[str, ...]

    @property
    def returns(self):
        return self.artifacts.portfolio_returns

    @property
    def current(self):
        return self.weights.iloc[-1]


@dataclass
class TrackingReport:
    """内存观察结果；绘图只消费结果，不重跑组合。"""
    config: TrackingConfig
    dataset: ResearchDataset
    classification: pd.DataFrame
    returns: pd.DataFrame
    eligible: pd.DataFrame
    momentum: dict[int, pd.DataFrame]
    roll_raw: pd.DataFrame
    roll_signal: pd.DataFrame
    receipts: pd.DataFrame
    metrics: dict[str, pd.DataFrame]
    runs: dict[str, BenchmarkRun]
    diagnostics: tuple[str, ...] = ()

    @property
    def end(self):
        return self.returns.index[-1]

    @property
    def names(self):
        return self.classification['label']


def truncate_at(frame, cutoff):
    """在滚动、排名或拟合前，按交易日期包含截止日地截断。"""
    if isinstance(frame.index, pd.MultiIndex) and 'timestamp' in frame.index.names:
        times = frame.index.get_level_values('timestamp')
    elif isinstance(frame.index, pd.DatetimeIndex):
        times = frame.index
    elif 'trading_date' in frame:
        times = pd.to_datetime(frame['trading_date'])
    else:
        raise ValueError('数据缺少可识别的日期轴。')
    return frame.loc[pd.DatetimeIndex(times).normalize() <= pd.Timestamp(cutoff).normalize()].copy()


def classify(frame):
    """使用规则库分类；航运归商品，股指和国债独立成池。"""
    out = frame.copy()
    if 'product' in out.columns:
        out = out.set_index('product')
    out['asset'] = '商品'
    out.loc[out['sector'] == 'stock_index', 'asset'] = '股指'
    out.loc[out['sector'] == 'treasury', 'asset'] = '国债'
    out['board'] = out['sector'].map(SECTORS).fillna(out['sector'])
    out['label'] = out.index + ' ' + out['product_name'].astype(str)
    return out


def cumulative_returns(returns, window):
    """完整窗口复合收益，不把缺失收益填零。"""
    return (1 + returns).rolling(window, min_periods=window).apply(np.prod, raw=True) - 1


def path_efficiency(returns, window):
    """累计对数收益绝对值除以路径长度；零路径记为缺失。"""
    logs = np.log1p(returns.where(returns > -1))
    length = logs.abs().rolling(window, min_periods=window).sum()
    return logs.rolling(window, min_periods=window).sum().abs() / length.where(length > 0)


def dispersion_decomposition(values, groups):
    """等权总体方差分解，组权重为该截面有效品种占比。"""
    groups = groups.reindex(values.columns)
    known = values.loc[:, groups.notna()]
    groups = groups.dropna()
    count, mean = known.count(axis=1), known.mean(axis=1)
    total = known.var(axis=1, ddof=0)
    between = pd.Series(0.0, index=values.index)
    within = between.copy()
    for group in groups.unique():
        part = known.loc[:, groups == group]
        share = part.count(axis=1) / count.where(count > 0)
        between += (share * (part.mean(axis=1) - mean).pow(2)).fillna(0)
        within += (share * part.var(axis=1, ddof=0)).fillna(0)
    return pd.DataFrame({'总方差': total, '板块间': between, '板块内': within}).where(count >= 2)


def forward_returns(returns, horizon):
    """t对应t+1至t+h的复合收益；未成熟标签保持缺失。"""
    return cumulative_returns(returns, horizon).shift(-horizon)


def rank_ic(signal, labels, minimum=5):
    """在共同非缺失品种内计算逐日Rank IC。"""
    labels = labels.reindex_like(signal)
    valid = signal.notna() & labels.notna()
    return signal.where(valid).rank(axis=1).corrwith(
        labels.where(valid).rank(axis=1), axis=1).where(valid.sum(axis=1) >= minimum)


def seasonal_receipt_position(series):
    """最新值相对过去五个完整年份同月分位，至少两个历史年份。"""
    series = series.dropna().sort_index()
    if series.empty:
        return np.nan
    end = series.index[-1]
    reference = series.loc[(series.index.month == end.month) & (series.index.year < end.year)
                           & (series.index.year >= end.year - 5)]
    if reference.index.year.nunique() < 2:
        return np.nan
    value = series.iloc[-1]
    return float(((reference < value).sum() + .5 * (reference == value).sum()) / len(reference))


def _cut_dataset(dataset, cutoff):
    """截断主表与辅助表；保留领域对象契约。"""
    panel = truncate_at(dataset.main_panel, cutoff)
    auxiliary = dict(dataset.auxiliary or {})
    for key in ('term_structure', 'warehouse_receipt'):
        auxiliary[key] = truncate_at(auxiliary[key], cutoff)
    return replace(dataset, main_panel=panel,
        universe=replace(dataset.universe, eligible=dataset.universe.eligible.reindex(panel.index),
            exclude_reason=dataset.universe.exclude_reason.reindex(panel.index)), auxiliary=auxiliary)


def _load(config):
    """复用预设取数；捕获长日志，保留有限诊断。"""
    warm_start = (pd.Timestamp(config.history_start) - pd.DateOffset(years=5)).date()
    sources = ('main_panel', 'classification',
        DataRequirement('term_structure', columns=(
            'Close', 'last_trade_date', 'is_dominant', 'OpenInterest', 'Volume'),
            request_params={'price_col': 'Close'}))
    messages = io.StringIO()
    root = logging.getLogger()
    old_handlers, old_level = root.handlers[:], root.level
    root.handlers = [logging.StreamHandler(messages)]
    root.setLevel(logging.WARNING)
    try:
        with redirect_stdout(io.StringIO()), warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            dataset, facade = presets.build_dataset_with_facade(start_date=warm_start,
                end_date=config.cutoff.date(), sources=sources)
            # 只补观察清单的仓单，避免不存在仓单的新上市品种阻塞全市场价格观察。
            frames = []
            for product in config.receipt_products:
                try:
                    frames.append(facade.get_warehouse_receipt_data(product,
                        start_date=warm_start, end_date=config.cutoff.date(), aggregate=True))
                except FileNotFoundError:
                    messages.write(f'仓单缺失：{product}\n')
            receipts = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
                columns=['trading_date', 'product', 'receipt_quantity'])
            dataset = replace(dataset, auxiliary={**dataset.auxiliary, 'warehouse_receipt': receipts})
        py_warnings = tuple(sorted({str(w.message)[:200] for w in caught}))
    finally:
        root.handlers, root.level = old_handlers, old_level
    diagnostics = tuple(line[:220] for line in messages.getvalue().splitlines() if line.strip())
    return _cut_dataset(dataset, config.cutoff), (*diagnostics, *py_warnings)


def compute_market_metrics(returns, eligible, momentum, classification, vol_window=60):
    """仅根据已截断数据计算结构，不使用全样本标准化。"""
    boards = classification['board'].reindex(returns.columns)
    basket = {}
    previous = eligible.shift(1, fill_value=False)
    for asset in ASSETS:
        cols = classification.index[classification['asset'] == asset].intersection(returns.columns)
        basket[asset] = returns[cols].where(previous[cols]).mean(axis=1)
    for board in boards[classification['asset'].reindex(returns.columns) == '商品'].unique():
        cols = boards.index[boards == board]
        basket[board] = returns[cols].where(previous[cols]).mean(axis=1)
    baskets = pd.DataFrame(basket)
    commodity = classification.index[classification['asset'] == '商品'].intersection(returns.columns)
    metrics = {
        'baskets': baskets,
        'dispersion': dispersion_decomposition(
            cumulative_returns(returns[commodity], 20).where(eligible[commodity]), boards),
        'basket_vol20': baskets.rolling(20, min_periods=20).std() * np.sqrt(252),
        'basket_vol60': baskets.rolling(60, min_periods=40).std() * np.sqrt(252),
    }
    for window, signal in momentum.items():
        metrics[f'efficiency_{window}'] = path_efficiency(returns, window).where(eligible)
        metrics[f'breadth_{window}'] = (signal > 0).where(signal.notna() & eligible)
    base = momentum[60].where(eligible)
    metrics['rank_stability'] = pd.DataFrame({asset: rank_ic(base[cols], base[cols].shift(20), minimum=2)
        for asset in ASSETS
        for cols in [classification.index[classification['asset'] == asset].intersection(base.columns)]})
    metrics['rank_forward'] = pd.DataFrame({f'{h}日': rank_ic(base[commodity], forward_returns(returns[commodity], h))
                                           for h in (5, 20)})
    metrics['asset_correlations'] = pd.DataFrame({f'{a} / {b}': baskets[a].rolling(vol_window, min_periods=40).corr(baskets[b])
        for a, b in (('商品', '股指'), ('商品', '国债'), ('股指', '国债'))})
    metrics['product_vol'] = returns.where(eligible).rolling(vol_window, min_periods=40).std()
    metrics['within_asset_correlations'] = pd.DataFrame({
        asset: mean_pair_correlation(
            returns[_products_from_classification(classification, asset)],
            eligible[_products_from_classification(classification, asset)], vol_window)
        for asset in ASSETS})
    return metrics


def _subset_dataset(dataset, products):
    """只筛选品种，不改变资格判定和时间约定。"""
    panel = dataset.main_panel.loc[dataset.main_panel.index.get_level_values('product').isin(products)]
    return replace(dataset, main_panel=panel, universe=replace(dataset.universe,
        eligible=dataset.universe.eligible.reindex(panel.index),
        exclude_reason=dataset.universe.exclude_reason.reindex(panel.index)))


def execute_benchmark(dataset, values, spec, *, name, asset, family, variant='', lookback=None):
    """权重与记账调用仓库实现，仅组装专题结果容器。"""
    signal = DiagnosticSignal(name=name, values=values.rename(name), source_stage='preprocessed',
                             factor_name=family, recipe={'variant': variant, 'lookback': lookback})
    runner = DiagnosticPortfolioExperimentRunner(signal, dataset, spec)
    weight_result = runner.run_weight()
    artifacts = compute_accounting_artifacts(cost=spec.cost, signal_values=values,
        weights=weight_result.target_weights,
        panel=dataset.main_panel[['True_Return']].rename(columns={'True_Return': 'true_return'}),
        timeline=weight_result.experiment_timeline, missing_return_policy='raise',
        annualization_factor=spec.annualization_factor,
        classification_df=(dataset.auxiliary or {}).get('classification'), sector_attribution_col=spec.sector_attribution_col)
    weights = weight_result.target_weights.unstack('product').fillna(0)
    np.testing.assert_allclose(artifacts.product_contributions.groupby(level='timestamp').sum(),
                               artifacts.portfolio_returns['gross_return'], atol=1e-12)
    return BenchmarkRun(name, asset, family, variant, lookback, values, weights, artifacts,
                        (*weight_result.warnings, *artifacts.warnings))


def run_benchmarks(dataset, classification, momentum, roll_signal, config):
    """18个时序、3个商品截面基准和1个目标波动率对照。"""
    results = {}
    base = dict(start=pd.Timestamp(config.history_start).date(), end=None,
        rebalance=RebalanceConfig(interval=1), missing_return_policy='raise',
        cost=replace(presets.base_cost_config, rate=config.cost_rate), sector_attribution_col='sector')
    risk = RiskConfig(config.vol_window, config.vol_min_periods)
    ts_spec = replace(presets.tsgo_base_spec, **base, risk=risk, clip_bound=None)
    cs_spec = replace(presets.mrls_base_spec, **base)
    for asset in ASSETS:
        products = classification.index[(classification['asset'] == asset)
            & ~classification.index.isin(config.benchmark_excluded_products)]
        subset = _subset_dataset(dataset, products)
        if subset.main_panel.empty:
            continue
        for length in config.momentum_windows:
            for variant in VARIANTS:
                values = momentum[length].reindex(columns=products).stack(dropna=False).reindex(subset.main_panel.index)
                if variant == '方向':
                    values = np.sign(values)
                name = f'{asset}·{variant}{length}'
                results[name] = execute_benchmark(subset, values, replace(ts_spec, name=name),
                    name=name, asset=asset, family='时序动量', variant=variant, lookback=length)
    commodity = _subset_dataset(dataset, classification.index[(classification['asset'] == '商品')
        & ~classification.index.isin(config.benchmark_excluded_products)])
    reversal = MomentumFactor(5, True, vol_lookback=config.vol_window,
                              vol_min_periods=config.vol_min_periods).compute(dataset.main_panel)
    for name, values, family in (
        ('商品·截面动量', momentum[60].stack(dropna=False), '截面动量'),
        ('商品·期限结构', roll_signal.stack(dropna=False), '期限结构'),
        ('商品·短期反转', -reversal, '短期反转')):
        values = values.reindex(commodity.main_panel.index)
        if values.dropna().nunique() < 2:
            raise ValueError(f'{name} 无足够有效信号，请检查截止日和覆盖。')
        results[name] = execute_benchmark(commodity, values, replace(cs_spec, name=name),
                                         name=name, asset='商品', family=family)
    name = '商品·连续60·目标波动率'
    spec = replace(presets.tstv_base_spec, **base, name=name, clip_bound=None,
        risk=replace(risk, covariance_lookback=60, covariance_min_periods=40, target_volatility=.1))
    values = momentum[60].stack(dropna=False).reindex(commodity.main_panel.index)
    results[name] = execute_benchmark(commodity, values, spec, name=name,
                                    asset='商品', family='风险缩放对照', variant='连续', lookback=60)
    return results


def build_report(config=None, *, dataset=None):
    """生成内存报告；可注入数据集验证截止日和对账。"""
    config = config or TrackingConfig()
    if dataset is None:
        dataset, diagnostics = _load(config)
    else:
        dataset, diagnostics = _cut_dataset(dataset, config.cutoff), ()
    classification = classify(dataset.auxiliary['classification'])
    returns = dataset.main_panel['True_Return'].unstack('product').sort_index()
    if returns.empty or returns.dropna(how='all').empty:
        raise ValueError('观察期没有可用行情。')
    returns = returns.loc[:returns.dropna(how='all').index[-1]]
    if returns.index[-1].normalize() < pd.Timestamp(config.history_start):
        raise ValueError('历史起点之后没有可用行情。')
    classification = classification.reindex(returns.columns)
    if classification['asset'].isna().any():
        raise ValueError('部分品种缺少规则库分类，不能静默归类。')
    eligible = dataset.universe.eligible.unstack('product').reindex_like(returns).fillna(False).astype(bool)
    momentum = {window: MomentumFactor(window, True, vol_lookback=config.vol_window,
        vol_min_periods=config.vol_min_periods).compute(dataset.main_panel).unstack('product').reindex_like(returns)
        for window in config.momentum_windows}
    factor = RollYieldFactor(combination='dominant_secondary', volnorm=False)
    inputs = {'main_panel': dataset.main_panel, 'term_structure': dataset.auxiliary['term_structure']}
    roll_raw = factor.compute(inputs).unstack('product').reindex_like(returns)
    diagnostics = (*diagnostics, f'期限结构因子警告共{len(factor.warnings)}条；以下保留前三条示例。',
                   *tuple(str(item)[:220] for item in factor.warnings[:3]))
    vol = rolling_volatility(dataset.main_panel['True_Return'], method='std', window=config.vol_window,
        min_periods=config.vol_min_periods).unstack('product').reindex_like(returns)
    roll_signal = roll_raw / (vol.where(vol > 0) * np.sqrt(252))
    receipts = dataset.auxiliary['warehouse_receipt'].copy()
    receipts['trading_date'] = pd.to_datetime(receipts['trading_date'])
    metrics = compute_market_metrics(returns, eligible, momentum, classification, config.vol_window)
    print(f'数据准备完成：{returns.shape[1]}个品种，行情至{returns.index[-1]:%Y-%m-%d}；运行风格基准。', flush=True)
    runs = run_benchmarks(dataset, classification, momentum, roll_signal, config)
    report = TrackingReport(config, dataset, classification, returns, eligible, momentum,
                            roll_raw, roll_signal, receipts, metrics, runs, tuple(diagnostics))
    print(summary(report), flush=True)
    return report


def summary(report):
    """有限状态摘要，不输出大表。"""
    end = report.receipts['trading_date'].max()
    receipt_text = '无数据' if pd.isna(end) else f'{end:%Y-%m-%d}'
    messages = [f'请求截止：{report.config.cutoff:%Y-%m-%d}；行情实际截止：{report.end:%Y-%m-%d}',
                f'仓单实际截止：{receipt_text}；基准与对照：{len(report.runs)}个。']
    messages.append('基准显式排除（市场观察仍保留）：' + (', '.join(report.config.benchmark_excluded_products) or '无'))
    if report.diagnostics:
        messages.append(f'加载诊断{len(report.diagnostics)}条；首条：{report.diagnostics[0][:160]}')
    return '\n'.join(messages)


def configure_style(dpi=75):
    """统一中文字体和单份PNG输出；不使用双倍分辨率。"""
    available = {f.name for f in font_manager.fontManager.ttflist}
    font = next((x for x in ('Microsoft YaHei', 'SimHei', 'Noto Sans CJK SC')
                 if x in available), 'DejaVu Sans')
    plt.rcParams.update({
        'font.family': font, 'font.size': 10, 'axes.titlesize': 11,
        'axes.labelsize': 9, 'axes.unicode_minus': False,
        'figure.dpi': dpi, 'savefig.dpi': dpi, 'axes.spines.top': False,
        'axes.spines.right': False, 'axes.grid': True, 'grid.alpha': .18,
        'legend.fontsize': 8, 'figure.facecolor': 'white',
    })
    try:
        from matplotlib_inline.backend_inline import set_matplotlib_formats
        set_matplotlib_formats('png')
    except ImportError:
        pass


def _finish(fig, report, title, *, dense=False):
    """单份调色板PNG，保留可读尺寸，显示后关闭以免重复输出。"""
    from IPython.display import Image, display
    from PIL import Image as PILImage
    fig.suptitle(f'{title}  |  行情截至 {report.end:%Y-%m-%d}', fontsize=13)
    for ax in fig.axes:
        if isinstance(ax.xaxis.get_major_locator(), mdates.DateLocator):
            lower, upper = ax.get_xlim()
            span = upper - lower
            if span < 25:
                ax.xaxis.set_major_locator(mdates.DayLocator(interval=max(1, int(np.ceil(span / 5)))))
                ax.xaxis.set_major_formatter(mdates.DateFormatter('%m-%d'))
            else:
                ax.xaxis.set_major_locator(mdates.MonthLocator(interval=max(1, int(np.ceil(span / 30.44 / 5)))))
                ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y' if span > 1500 else '%y-%m'))
            ax.tick_params(axis='x', rotation=20, labelsize=8)
    fig.tight_layout(rect=(0, 0, 1, .965))
    buffer = io.BytesIO()
    fig.savefig(buffer, format='png', dpi=min(95, max(report.config.figure_dpi, 95))
                if dense else report.config.figure_dpi, bbox_inches='tight')
    plt.close(fig)
    # 保留256色和无抖动，压缩曲线/热图，避免JPEG文字伪影。
    with PILImage.open(buffer) as source:
        compact = source.convert('RGB').quantize(colors=256, dither=PILImage.Dither.NONE)
        output = io.BytesIO()
        compact.save(output, format='PNG', optimize=True)
    display(Image(data=output.getvalue(), format='png'))


def _recent(report, frame):
    start = max(pd.Timestamp(report.config.history_start),
                report.end - pd.DateOffset(years=report.config.display_years))
    return frame.loc[frame.index >= start]


def _lines(ax, frame, *, percent=False, zero=False):
    if isinstance(frame, pd.Series):
        frame = frame.to_frame()
    for column in frame:
        ax.plot(frame.index, frame[column], label=str(column), linewidth=1.15)
    if len(frame.columns):
        ax.legend(loc='best', ncol=2 if len(frame.columns) > 4 else 1)
    if percent:
        ax.yaxis.set_major_formatter(PercentFormatter(1))
    if zero:
        ax.axhline(0, color='#555555', linewidth=.6)
    ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=6))
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y-%m'))
    ax.tick_params(axis='x', rotation=20)


def _heat(ax, frame, *, title='', bound=None, cmap='RdBu_r', percent=False):
    """缺失为灰，零值保留；色标对同图分面保持相同口径。"""
    if frame.empty:
        ax.text(.5, .5, '样本不足 / 无有效数据', ha='center', va='center', transform=ax.transAxes)
        ax.set_axis_off()
        return
    values = frame.to_numpy(dtype=float)
    finite = np.abs(values[np.isfinite(values)])
    limit = bound if bound is not None else (float(finite.max()) if finite.size else 1)
    limit = max(limit, 1e-8)
    palette = plt.get_cmap(cmap).copy()
    palette.set_bad('#dddddd')
    image = ax.imshow(values, aspect='auto', interpolation='nearest', cmap=palette,
                      vmin=-limit, vmax=limit)
    ax.set_yticks(range(len(frame)), [str(x) for x in frame.index], fontsize=8)
    ax.set_xticks(range(len(frame.columns)), [str(x) for x in frame.columns], fontsize=8,
                  rotation=35, ha='right')
    ax.grid(False)
    ax.set_title(title)
    bar = ax.figure.colorbar(image, ax=ax, fraction=.035, pad=.025)
    if percent:
        bar.ax.yaxis.set_major_formatter(PercentFormatter(1))


def _products(report, asset='商品', *, active=True):
    mask = report.classification['asset'] == asset
    if active:
        mask &= report.eligible.iloc[-1].reindex(mask.index, fill_value=False)
    return report.classification.loc[mask].sort_values(['board', 'product_name']).index


def _runs(report, asset=None, family=None, include_overlay=False):
    return [run for run in report.runs.values()
            if (asset is None or run.asset == asset)
            and (family is None or run.family == family)
            and (include_overlay or run.family != '风险缩放对照')]


def _return_matrix(report, names=None):
    names = names or [r.name for r in _runs(report)]
    return pd.DataFrame({name: report.runs[name].returns['proxy_net_return'] for name in names})


def _short(name):
    return name.replace('商品·', '').replace('·目标波动率', '·目标波动')


def plot_coverage(report):
    """各数据源时间边界与有效品种数。"""
    fig, axes = plt.subplots(1, 2, figsize=(12, 4))
    sources = {'行情': report.dataset.main_panel,
               '期限结构': report.dataset.auxiliary['term_structure'],
               '仓单': report.receipts}
    for i, (name, data) in enumerate(sources.items()):
        if data.empty:
            axes[0].text(.1, i, name + '：无数据', transform=axes[0].get_yaxis_transform())
            continue
        if 'trading_date' in data.columns and not isinstance(data.index, pd.MultiIndex):
            times = pd.to_datetime(data['trading_date'])
        else:
            times = data.index.get_level_values('timestamp')
        start, end = pd.Timestamp(min(times)), pd.Timestamp(max(times))
        axes[0].plot([start, end], [i, i], linewidth=6, solid_capstyle='round')
        axes[0].text(end, i + .14, f'{end:%Y-%m-%d}', ha='right', fontsize=9)
    axes[0].axvline(report.config.cutoff, color='black', linestyle='--', label='请求截止日')
    axes[0].set_yticks(range(3), list(sources))
    axes[0].set_ylim(-.5, 2.8)
    axes[0].set_title('数据实际覆盖：不同来源不强制同步')
    axes[0].xaxis.set_major_formatter(mdates.DateFormatter('%Y'))
    axes[0].legend()
    counts = pd.DataFrame({asset: report.eligible[_products(report, asset, active=False)].sum(axis=1)
                           for asset in ASSETS})
    _lines(axes[1], _recent(report, counts))
    axes[1].set_title('动态准入品种数量')
    _finish(fig, report, '01 数据覆盖与新鲜度')


def plot_market_paths(report):
    """研究篮子采用前一日准入资格，当期等权；不是官方指数。"""
    fig, axes = plt.subplots(1, 2, figsize=(12, 5))
    baskets = report.metrics['baskets']
    shown = _recent(report, baskets[list(ASSETS)])
    _lines(axes[0], (1 + shown).cumprod())
    axes[0].set_title('三类期货等权研究篮子：展示期起点归一')
    periods = report.config.recent_windows
    recent = pd.DataFrame({f'{h}日': cumulative_returns(baskets, h).iloc[-1] for h in periods})
    recent.plot.barh(ax=axes[1], width=.75)
    axes[1].xaxis.set_major_formatter(PercentFormatter(1))
    axes[1].set_title('资产类别与商品板块近期收益')
    axes[1].set_ylabel('')
    axes[1].legend(ncol=3)
    _finish(fig, report, '02 市场方向与板块分化')


def plot_strength(report):
    """所有当前准入品种按板块分组，不按近期表现挑选。"""
    products = list(_products(report)) + list(_products(report, '股指')) + list(_products(report, '国债'))
    data = pd.DataFrame({f'{h}日': report.momentum[h].iloc[-1].reindex(products)
                         for h in report.config.momentum_windows})
    labels = report.classification.reindex(products)
    data.index = labels['board'] + ' | ' + labels['label']
    chunks = np.array_split(np.arange(len(data)), 3)
    height = max(5, max(map(len, chunks)) * .24 + 1.5)
    fig, axes = plt.subplots(1, 3, figsize=(13, height))
    bound = max(2, np.nanmax(np.abs(data.to_numpy())) if data.notna().any().any() else 2)
    for i, chunk in enumerate(chunks):
        _heat(axes[i], data.iloc[chunk], bound=bound, title=f'品种分面 {i + 1}')
    _finish(fig, report, '03 归一化动量地图：强弱与周期分歧', dense=True)


def plot_trend_structure(report):
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    products = _products(report, active=False)
    for h in report.config.momentum_windows:
        values = _recent(report, report.metrics[f'efficiency_{h}'][products])
        axes[0].plot(values.index, values.median(axis=1), label=f'{h}日中位数')
        if h == 60:
            axes[0].fill_between(values.index, values.quantile(.25, axis=1),
                                  values.quantile(.75, axis=1), alpha=.12, label='60日四分位区间')
    axes[0].set_ylim(0, 1)
    axes[0].set_title('商品路径效率：过去是否走得顺')
    axes[0].legend(fontsize=8)
    breadth = report.metrics['breadth_60']
    data = pd.DataFrame({asset: breadth[_products(report, asset, active=False)].mean(axis=1)
                         for asset in ASSETS})
    _lines(axes[1], _recent(report, data), percent=True)
    axes[1].axhline(.5, color='gray', linewidth=.7, linestyle='--')
    axes[1].set_ylim(0, 1)
    axes[1].set_title('60日动量为正的品种占比')
    _finish(fig, report, '04 方向一致性与路径效率')


def plot_persistence(report):
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    stability = report.metrics['rank_stability'].rolling(20, min_periods=10).mean()
    _lines(axes[0], _recent(report, stability), zero=True)
    axes[0].set_title('与20日前的排名相关：20日均值')
    forward = report.metrics['rank_forward'].rolling(60, min_periods=40).mean()
    _lines(axes[1], _recent(report, forward), zero=True)
    axes[1].set_title('商品动量排名 → 后续收益Rank IC：60日均值')
    axes[1].set_xlabel('历史信号日期；右端未成熟样本不显示')
    _finish(fig, report, '05 排名稳定与可实现的延续关系')


def plot_dispersion(report):
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    data = _recent(report, report.metrics['dispersion'])
    _lines(axes[0], data[['总方差', '板块间', '板块内']])
    axes[0].set_title('商品20日收益截面方差：同一样本、等权')
    axes[0].ticklabel_format(axis='y', style='sci', scilimits=(0, 0))
    share = data[['板块间', '板块内']].div(data['总方差'].where(data['总方差'] > 0), axis=0)
    axes[1].stackplot(share.index, share.fillna(0).T, labels=share.columns, alpha=.7)
    axes[1].set_ylim(0, 1)
    axes[1].yaxis.set_major_formatter(PercentFormatter(1))
    axes[1].legend()
    axes[1].set_title('分化位置：板块间 / 板块内占比')
    _finish(fig, report, '06 分化发生在哪里')


def plot_volatility(report):
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.5))
    for asset in ASSETS:
        v20 = _recent(report, report.metrics['basket_vol20'][asset])
        line, = axes[0].plot(v20.index, v20, label=f'{asset}20日')
        v60 = _recent(report, report.metrics['basket_vol60'][asset])
        axes[0].plot(v60.index, v60, linestyle='--', color=line.get_color(), alpha=.7)
    axes[0].yaxis.set_major_formatter(PercentFormatter(1))
    axes[0].legend()
    axes[0].set_title('篮子年化波动：实20日/虚60日')
    _lines(axes[1], _recent(report, report.metrics['asset_correlations']), zero=True)
    axes[1].set_ylim(-1, 1)
    axes[1].set_title('资产类别篮子的60日相关性')
    _lines(axes[2], _recent(report, report.metrics['within_asset_correlations']), zero=True)
    axes[2].set_ylim(-1, 1)
    axes[2].set_title('各类内部品种：60日平均两两相关')
    _finish(fig, report, '07 波动与关联：同时看跨资产与内部共同变化')

def plot_curves(report):
    fig, axes = plt.subplots(1, 3, figsize=(14, 5.5))
    products = _products(report)
    curves = report.roll_raw[products].where(report.eligible[products])
    boards = report.classification['board']
    historical = curves.loc[curves.index >= pd.Timestamp(report.config.history_start)]
    positions = {}
    for board in sorted(boards.reindex(products).unique()):
        cols = products[boards.reindex(products) == board]
        latest = curves[cols].iloc[-1].dropna()
        if latest.empty:
            continue
        axes[0].scatter(latest, [board] * len(latest), s=18, alpha=.7)
        positions[board] = pd.Series({p: historical[p].rank(pct=True).iloc[-1]
                                      for p in latest.index}).median()
    axes[0].axvline(0, color='black', linewidth=.7)
    axes[0].xaxis.set_major_formatter(PercentFormatter(1))
    axes[0].set_title('当前主次合约年化价差')
    trend = {}
    for board in ('能源', '化工', '贵金属', '有色', '钢材', '油脂油料'):
        cols = products[boards.reindex(products) == board]
        if len(cols):
            trend[board] = curves[cols].median(axis=1).rolling(20, min_periods=10).mean()
    _lines(axes[1], _recent(report, pd.DataFrame(trend)), percent=True, zero=True)
    axes[1].set_title('代表板块中位数：20日平滑')
    position = pd.Series(positions).sort_values()
    axes[2].barh(position.index, position, color='#568da5')
    axes[2].axvline(.5, color='gray', linestyle='--', linewidth=.7)
    axes[2].set_xlim(0, 1)
    axes[2].xaxis.set_major_formatter(PercentFormatter(1))
    axes[2].set_title('当前值历史分位的板块中位数')
    axes[2].set_xlabel(f'{report.config.history_start}起的可用历史，含当前值')
    _finish(fig, report, '08 期限结构：固定合约口径，不等同跨期交易')

def receipt_observations(report):
    """按行情交易日轴计算20期变化，不把滞后仓单补成当前值。"""
    observations = []
    history = {}
    calendar = report.returns.index.normalize()
    for product in report.config.receipt_products:
        rows = report.receipts.loc[report.receipts['product'] == product]
        series = rows.groupby('trading_date')['receipt_quantity'].sum(min_count=1).sort_index()
        history[product] = series
        if series.empty:
            observations.append((product, np.nan, np.nan, pd.NaT))
            continue
        last = series.index[-1]
        aligned = series.reindex(calendar[calendar <= last])
        current = aligned.iloc[-1] if len(aligned) else np.nan
        previous = aligned.iloc[-21] if len(aligned) > 20 else np.nan
        change = current / previous - 1 if pd.notna(previous) and previous > 0 else np.nan
        observations.append((product, change, seasonal_receipt_position(series), last))
    frame = pd.DataFrame(observations, columns=['product', '20日变化', '季节分位', '实际截止']).set_index('product')
    return frame, history


def plot_receipts(report):
    observations, history = receipt_observations(report)
    fig, axes = plt.subplots(2, 3, figsize=(12, 7))
    for ax, (product, series) in zip(axes.flat, history.items()):
        if series.empty:
            ax.text(.5, .5, product + ' 无数据', transform=ax.transAxes, ha='center')
            continue
        recent = series.loc[series.index >= series.index[-1] - pd.DateOffset(years=2)]
        ax.plot(recent.index, recent, linewidth=1)
        row = observations.loc[product]
        change = '缺失' if pd.isna(row['20日变化']) else f"{row['20日变化']:+.1%}"
        position = '样本不足' if pd.isna(row['季节分位']) else f"{row['季节分位']:.0%}"
        ax.set_title(f"{product} 截至{series.index[-1]:%Y-%m-%d}\n20日变化 {change}；同月分位 {position}", fontsize=10)
        ax.set_ylabel('该品种原始仓单单位')
        ax.tick_params(axis='x', rotation=25, labelsize=8)
    _finish(fig, report, '09 仓单：每个品种独立数量口径，滞后不前填')


def plot_trend_performance(report):
    fig, axes = plt.subplots(3, 2, figsize=(13, 10))
    colors = {20: '#1976a3', 60: '#d17617', 120: '#6e5598'}
    for row, asset in enumerate(ASSETS):
        for run in _runs(report, asset, '时序动量'):
            returns = _recent(report, run.returns['proxy_net_return'])
            nav = (1 + returns).cumprod()
            style = '-' if run.variant == '连续' else '--'
            label = f'{run.variant}{run.lookback}'
            axes[row, 0].plot(nav.index, nav, linestyle=style, color=colors.get(run.lookback), label=label, linewidth=1)
            axes[row, 1].plot(nav.index, nav / nav.cummax().clip(lower=1) - 1, linestyle=style,
                              color=colors.get(run.lookback), linewidth=1)
        axes[row, 0].set_title(f'{asset}：连续 vs 方向，展示期净值归一')
        axes[row, 1].set_title(f'{asset}：展示期内回撤')
        axes[row, 0].legend(ncol=3, fontsize=8)
        axes[row, 1].yaxis.set_major_formatter(PercentFormatter(1))
    _finish(fig, report, '10 两种动量映射 × 三种周期 × 三类市场')


def plot_cross_section_performance(report):
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    for family in ('截面动量', '期限结构', '短期反转'):
        run = report.runs[f'商品·{family}']
        returns = _recent(report, run.returns['proxy_net_return'])
        nav = (1 + returns).cumprod()
        axes[0].plot(nav.index, nav, label=family)
        axes[1].plot(nav.index, nav / nav.cummax().clip(lower=1) - 1, label=family)
    for ax in axes:
        ax.legend()
    axes[0].set_title('展示期净值归一')
    axes[1].set_title('展示期内回撤')
    axes[1].yaxis.set_major_formatter(PercentFormatter(1))
    _finish(fig, report, '11 商品截面收益机制')


def plot_style_returns(report):
    returns = _return_matrix(report)
    fig, axes = plt.subplots(1, 2, figsize=(13, 8))
    recent = pd.DataFrame({f'{h}日': (1 + returns.tail(h)).prod(min_count=h) - 1
                           for h in report.config.recent_windows})
    # 风险不是收益的替代，单列实际实现波动作为比较背景。
    recent['60日年化波动'] = returns.tail(60).std() * np.sqrt(252)
    _heat(axes[0], recent, title='代理净收益及风险水平', percent=True)
    months = returns.resample('MS').apply(lambda x: (1 + x).prod(min_count=1) - 1).tail(12).T
    months.columns = [f'{x:%y-%m}' for x in months.columns]
    _heat(axes[1], months, title='近12个自然月；最后一列为截至日累计', percent=True)
    _finish(fig, report, '12 风格近期表现：同敞口不意味着同风险', dense=True)


def plot_signal_relations(report):
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.5))
    products = _products(report, active=False)
    labels = forward_returns(report.returns[products], 5)
    for family in ('截面动量', '期限结构', '短期反转'):
        signal = report.runs[f'商品·{family}'].signal.unstack('product').reindex_like(labels)
        ic = rank_ic(signal.where(report.eligible[products]), labels).rolling(60, min_periods=40).mean()
        shown = _recent(report, ic)
        axes[0].plot(shown.index, shown, label=family, linewidth=1)
    axes[0].axhline(0, color='gray', linewidth=.6)
    axes[0].legend(fontsize=8)
    axes[0].set_title('商品：未来5日Rank IC，60日均值')
    for asset in ASSETS:
        cols = _products(report, asset, active=False)
        sign = np.sign(report.momentum[60][cols].shift(1))
        valid = sign.notna() & report.returns[cols].notna() & report.eligible[cols].shift(1, fill_value=False) & sign.ne(0)
        hits = (sign == np.sign(report.returns[cols])).where(valid).mean(axis=1).rolling(60, min_periods=40).mean()
        shown = _recent(report, hits)
        axes[1].plot(shown.index, shown, label=asset, linewidth=1)
        a = report.runs[f'{asset}·连续60'].returns['proxy_net_return']
        b = report.runs[f'{asset}·方向60'].returns['proxy_net_return']
        difference = _recent(report, (a - b).rolling(20, min_periods=20).sum())
        axes[2].plot(difference.index, difference, label=asset, linewidth=1)
    axes[1].axhline(.5, color='gray', linewidth=.6)
    axes[1].yaxis.set_major_formatter(PercentFormatter(1))
    axes[1].set_title('60日方向命中率：两种映射方向相同')
    axes[1].legend()
    axes[2].axhline(0, color='gray', linewidth=.6)
    axes[2].yaxis.set_major_formatter(PercentFormatter(1))
    axes[2].set_title('连续−方向：近20日收益算术差')
    axes[2].legend()
    _finish(fig, report, '13 信号关系与幅度配置的区别')


def plot_cost_and_scaling(report):
    fig, axes = plt.subplots(2, 2, figsize=(12, 7))
    names = ['商品·连续60', '商品·方向60', '商品·截面动量', '商品·短期反转']
    for name in names:
        run = report.runs[name]
        data = _recent(report, run.returns)
        axes[0, 0].plot(data.index, data['cost'].rolling(20, min_periods=20).sum(), label=_short(name))
        turnover = _recent(report, run.artifacts.turnover).rolling(20, min_periods=20).mean()
        axes[0, 1].plot(turnover.index, turnover, label=_short(name))
    axes[0, 0].set_title('20日成本拖累：毛收益减代理净收益')
    axes[0, 0].yaxis.set_major_formatter(PercentFormatter(1))
    axes[0, 1].set_title('20日平均单边换手')
    for name in ('商品·连续60', '商品·连续60·目标波动率'):
        run = report.runs[name]
        data = _recent(report, run.returns)
        axes[1, 0].plot(data.index, (1 + data['proxy_net_return']).cumprod(), label=_short(name))
        gross = _recent(report, run.weights.abs().sum(axis=1))
        axes[1, 1].plot(gross.index, gross, label=_short(name))
    axes[1, 0].set_title('固定总敞口与10%目标波动率：代理净值')
    axes[1, 1].set_title('实际总绝对敞口：展示风险缩放')
    for ax in axes.flat:
        ax.legend(fontsize=8)
    _finish(fig, report, '14 成本与风险缩放：沿用仓库记账口径')



def plot_current_weights(report):
    """商品拆为两个分面，保证全部品种标签可读。"""
    fig = plt.figure(figsize=(14, 11))
    grid = fig.add_gridspec(2, 2, height_ratios=[3, 1.25])
    products = _products(report)
    runs = _runs(report, '商品')
    commodity = pd.DataFrame({_short(run.name): run.current.reindex(products) for run in runs})
    bound = max(float(commodity.abs().max().max()), 1e-8)
    for i, part in enumerate(np.array_split(np.arange(len(commodity)), 2)):
        ax = fig.add_subplot(grid[0, i])
        data = commodity.iloc[part].copy()
        data.index = report.names.reindex(data.index)
        _heat(ax, data, bound=bound, title=f'商品最新决策权重 {i + 1}/2', percent=True)
    for i, asset in enumerate(('股指', '国债')):
        ax = fig.add_subplot(grid[1, i])
        products = _products(report, asset)
        data = pd.DataFrame({_short(run.name): run.current.reindex(products)
                             for run in _runs(report, asset)})
        data.index = report.names.reindex(products)
        _heat(ax, data, title=f'{asset}最新决策权重', percent=True)
    _finish(fig, report, '15 当前持仓：决策已形成，下一期收益尚未实现', dense=True)

def exposure_by_board(report, run):
    """研究权重按规则库板块聚合；不解释为风险贡献。"""
    boards = report.classification['board'].reindex(run.weights.columns)
    net = run.weights.T.groupby(boards).sum().T
    gross = run.weights.abs().T.groupby(boards).sum().T
    return net, gross


def plot_exposures(report):
    fig, axes = plt.subplots(2, 2, figsize=(13, 8))
    runs = _runs(report, '商品')
    nets, grosses = {}, {}
    for run in runs:
        net, gross = exposure_by_board(report, run)
        nets[_short(run.name)], grosses[_short(run.name)] = net.iloc[-1], gross.iloc[-1]
    _heat(axes[0, 0], pd.DataFrame(nets).T, title='商品板块净敞口', percent=True)
    _heat(axes[0, 1], pd.DataFrame(grosses).T, title='商品板块总绝对敞口', percent=True)
    net, _ = exposure_by_board(report, report.runs['商品·连续60'])
    _lines(axes[1, 0], net.tail(63), percent=True, zero=True)
    axes[1, 0].set_title('连续60：近三个月板块净敞口')
    for name in ('商品·连续60', '商品·方向60', '商品·截面动量'):
        weights = report.runs[name].weights
        relative = weights.abs().div(weights.abs().sum(axis=1).replace(0, np.nan), axis=0)
        concentration = relative.pow(2).sum(axis=1, min_count=1)
        shown = _recent(report, concentration)
        axes[1, 1].plot(shown.index, shown, label=_short(name))
    axes[1, 1].set_title('权重HHI：越大越集中；不是风险贡献')
    axes[1, 1].legend()
    _finish(fig, report, '16 板块暴露与权重集中度', dense=True)


def contribution_window(run, window):
    """选取最后N个收益实现日；贡献按日加总，不冒充复利收益。"""
    dates = run.returns.index[-window:]
    contribution = run.artifacts.product_contributions
    return contribution.loc[contribution.index.get_level_values('timestamp').isin(dates)]


def plot_contributions(report):
    fig, axes = plt.subplots(1, 2, figsize=(14, 8))
    sectors, directions = {}, {}
    n = report.config.contribution_window
    for run in _runs(report):
        contribution = contribution_window(run, n)
        total = contribution.groupby(level='product').sum()
        boards = report.classification['board'].reindex(total.index)
        sectors[run.name] = total.groupby(boards).sum()
        directions[run.name] = run.artifacts.direction_attribution.tail(n).sum().rename(
            {'long_contribution': '多头', 'short_contribution': '空头'})
    sector_frame = pd.DataFrame(sectors).T.fillna(0)
    sector_frame.plot.barh(stacked=True, ax=axes[0], width=.75, colormap='tab20')
    axes[0].legend(fontsize=7, ncol=5, loc='upper center', bbox_to_anchor=(.5, -.10))
    pd.DataFrame(directions).T.plot.barh(stacked=True, ax=axes[1], width=.75,
                                        color=['#287ba5', '#d67b3e'])
    for ax in axes:
        ax.xaxis.set_major_formatter(PercentFormatter(1))
        ax.axvline(0, color='black', linewidth=.7)
        ax.set_ylabel('')
        ax.tick_params(axis='y', labelsize=8)
    axes[0].set_title(f'近{n}日板块贡献：逐日贡献算术累计')
    axes[1].set_title('同一窗口多空贡献：按持仓方向归类')
    _finish(fig, report, '17 盈亏来源：各分项加总为同期毛收益之和', dense=True)


def plot_product_contributions(report):
    n = report.config.contribution_window
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    names = ['商品·连续60', '商品·方向60', '商品·截面动量',
             '商品·期限结构', '股指·连续60', '国债·连续60']
    for ax, name in zip(axes.flat, names):
        run = report.runs[name]
        total = contribution_window(run, n).groupby(level='product').sum()
        order = total.abs().nlargest(10).index
        selected = total.reindex(order)
        labels = report.names.reindex(order)
        other = total.drop(order).sum()
        selected.index = labels
        selected.loc['其余品种合计'] = other
        ax.barh(range(len(selected)), selected, color=np.where(selected >= 0, '#bc4d42', '#2c8297'))
        ax.set_yticks(range(len(selected)), selected.index, fontsize=8)
        ax.invert_yaxis()
        ax.axvline(0, color='gray', linewidth=.6)
        ax.xaxis.set_major_formatter(PercentFormatter(1))
        ax.tick_params(axis='x', labelsize=8)
        ax.set_title(name)
    _finish(fig, report, f'18 近{n}日关键品种贡献：正负均按绝对贡献选取', dense=True)


def weight_similarity(weights):
    """有符号余弦相似度；空仓行列为缺失，不伪造分散。"""
    norm = np.sqrt(weights.pow(2).sum(axis=1))
    return (weights @ weights.T).div(norm, axis=0).div(norm, axis=1)


def plot_overlap(report):
    fig, axes = plt.subplots(2, 3, figsize=(14, 9))
    for column, asset in enumerate(ASSETS):
        runs = _runs(report, asset)
        weights = pd.DataFrame({run.name: run.current for run in runs}).T.fillna(0)
        similarity = weight_similarity(weights)
        similarity.index = [_short(x) for x in similarity.index]
        similarity.columns = [_short(x) for x in similarity.columns]
        _heat(axes[0, column], similarity, bound=1, title=f'{asset}：当前持仓余弦相似度')
        for length in report.config.momentum_windows:
            a = report.runs[f'{asset}·连续{length}'].returns['proxy_net_return']
            b = report.runs[f'{asset}·方向{length}'].returns['proxy_net_return']
            corr = a.rolling(60, min_periods=40).corr(b)
            shown = _recent(report, corr)
            axes[1, column].plot(shown.index, shown, label=f'{length}日', linewidth=1)
        axes[1, column].legend()
        axes[1, column].set_ylim(-1, 1)
        axes[1, column].set_title('连续与方向：60日滚动收益相关')
    _finish(fig, report, '19 机制之间的共同暴露：不能据此认定行业拥挤', dense=True)


def static_scenarios(report):
    """对冻结的最新仓位施加价格冲击，不模拟调仓、成本或成交。"""
    classes = report.classification
    vol = report.returns.rolling(report.config.vol_window,
        min_periods=report.config.vol_min_periods).std().iloc[-1]
    shocks = pd.DataFrame(0.0, index=report.returns.columns,
                           columns=['商品普跌1σ', '能化跌/黑色涨1σ', '股指跌/国债涨1σ'])
    commodity = classes['asset'] == '商品'
    shocks.loc[commodity, '商品普跌1σ'] = -vol[commodity]
    energy = commodity & classes['asset_class'].eq('energy_chemical')
    ferrous = commodity & classes['asset_class'].eq('ferrous_metal')
    shocks.loc[energy, '能化跌/黑色涨1σ'] = -vol[energy]
    shocks.loc[ferrous, '能化跌/黑色涨1σ'] = vol[ferrous]
    shocks.loc[classes['asset'] == '股指', '股指跌/国债涨1σ'] = -vol[classes['asset'] == '股指']
    shocks.loc[classes['asset'] == '国债', '股指跌/国债涨1σ'] = vol[classes['asset'] == '国债']
    result = {}
    for run in _runs(report):
        weights = run.current.reindex(shocks.index, fill_value=0)
        sensitivity = shocks.mul(weights, axis=0).sum(axis=0)
        missing = shocks.isna().mul(weights.ne(0), axis=0).any(axis=0)
        result[run.name] = sensitivity.mask(missing)
    return pd.DataFrame(result).T


def plot_scenarios(report):
    fig, ax = plt.subplots(figsize=(11, 8))
    data = static_scenarios(report)
    data.plot.barh(ax=ax, width=.8, color=['#6a8aa5', '#d29857', '#6b9b86'])
    ax.axvline(0, color='black', linewidth=.7)
    ax.xaxis.set_major_formatter(PercentFormatter(1))
    ax.set_title('每个受冲击品种采用自身60日单日波动率；其余价格不变')
    ax.legend(loc='best', fontsize=8)
    ax.tick_params(axis='y', labelsize=8)
    ax.set_ylabel('')
    _finish(fig, report, '20 静态敏感性：冻结当前仓位，不是预测或损失上限')


def audit_report(report):
    """检查截止日与既有记账对账，不另生成交易收益。"""
    cutoff = report.config.cutoff
    assert report.end.normalize() <= cutoff
    for key in ('term_structure', 'warehouse_receipt'):
        data = report.dataset.auxiliary[key]
        if len(data):
            assert len(truncate_at(data, cutoff)) == len(data)
    variance = report.metrics['dispersion'].dropna()
    np.testing.assert_allclose(variance['总方差'], variance['板块间'] + variance['板块内'], atol=1e-12)
    for run in report.runs.values():
        assert run.weights.index.max().normalize() <= cutoff
        assert run.weights.index[-1] not in run.artifacts.turnover.index
        assert run.returns.index.max() <= run.weights.index.max()
        contribution = run.artifacts.product_contributions.groupby(level='timestamp').sum()
        np.testing.assert_allclose(contribution, run.returns['gross_return'], atol=1e-12)
        direction = run.artifacts.direction_attribution.sum(axis=1)
        np.testing.assert_allclose(direction.reindex(contribution.index), contribution, atol=1e-12)
        sector = run.artifacts.sector_attribution.groupby(level='timestamp').sum()
        np.testing.assert_allclose(sector.reindex(contribution.index), contribution, atol=1e-12)
        np.testing.assert_allclose(run.returns['gross_return'] - run.returns['cost'],
                                   run.returns['proxy_net_return'], atol=1e-12)
    return f'验证通过：{len(report.runs)}个基准/对照；截止日、期末持仓与品种/板块/多空贡献对账一致。'







def _products_from_classification(classification, asset):
    """内存分类索引，不作当前时点筛选。"""
    return classification.index[classification['asset'] == asset]


def mean_pair_correlation(returns, eligible, window=60):
    """当期准入且完整窗口有效的品种间平均相关；不足两品种不计算。"""
    values = returns.to_numpy(dtype=float)
    qualified = eligible.reindex_like(returns).fillna(False).to_numpy(bool)
    result = pd.Series(np.nan, index=returns.index, dtype=float)
    for end in range(window - 1, len(returns)):
        sample = values[end - window + 1:end + 1]
        valid = qualified[end] & np.isfinite(sample).all(axis=0)
        candidates = np.flatnonzero(valid)
        if len(candidates) < 2:
            continue
        candidates = candidates[np.std(sample[:, candidates], axis=0) > 0]
        count = len(candidates)
        if count >= 2:
            corr = np.corrcoef(sample[:, candidates], rowvar=False)
            result.iloc[end] = (corr.sum() - count) / (count * (count - 1))
    return result

