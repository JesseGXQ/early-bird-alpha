"""市场跟踪的截止日、收益口径、数据缺失和仓库记账复用验证。"""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from factors import presets
from factors.diagnostic_portfolio import DiagnosticPortfolioExperimentRunner
from factors.diagnostic_portfolio.models import DiagnosticSignal, RebalanceConfig, RiskConfig
from factors.models import DataQualitySummary, DatasetSpec, ResearchDataset
from factors.universe import Universe
from research.experiments.market_tracking import support as mt


@pytest.fixture
def dataset():
    """三个市场的合成面板；包含预热期、新上市品种和非平凡曲线。"""
    dates = pd.bdate_range('2014-05-01', periods=340)
    products = list('ABCDEFGHIJ')
    index = pd.MultiIndex.from_product([dates, products], names=['timestamp', 'product'])
    rng = np.random.default_rng(221)
    values = rng.normal(.0002, .012, (len(dates), len(products)))
    values[:, 6:8] /= 2
    values[:, 8:] /= 8
    panel = pd.DataFrame({'True_Return': values.ravel(), 'Volume': 20000,
                          'OpenInterest': 30000, 'trading_date': index.get_level_values('timestamp')}, index=index)
    eligible = pd.Series(True, index=index)
    eligible.loc[(slice(None, dates[200]), 'J')] = False
    classes = pd.DataFrame({
        'product': products, 'product_name': products,
        'asset_class': ['energy_chemical'] * 3 + ['ferrous_metal'] * 3 + ['financial'] * 4,
        'sector': ['energy'] * 3 + ['steel_products'] * 3 + ['stock_index'] * 2 + ['treasury'] * 2})
    rows = []
    for t, day in enumerate(dates):
        for p, product in enumerate(products):
            for near in (True, False):
                rows.append((day, product, product + ('01' if near else '02'),
                             100 + p + np.sin(t / 30) + (0 if near else p / 8 + np.cos(t / 21)),
                             (day + pd.Timedelta(days=30 if near else 150)).date(),
                             near, 3000.0 if near else 2000.0, 1200.0))
    term = pd.DataFrame(rows, columns=['timestamp', 'product', 'contract', 'Close',
        'last_trade_date', 'is_dominant', 'OpenInterest', 'Volume']).set_index(['timestamp', 'product', 'contract'])
    receipts = pd.DataFrame({'trading_date': dates, 'product': 'A',
                             'receipt_quantity': 100 + np.arange(len(dates)) % 70})
    spec = DatasetSpec(facade_config=presets.default_facade_config(), products=tuple(products), data_requirements=())
    quality = DataQualitySummary(True, len(panel), None, {}, (), ())
    return ResearchDataset(spec, panel, quality, Universe(eligible, pd.Series('', index=index)),
        {'classification': classes, 'term_structure': term, 'warehouse_receipt': receipts})


def test_cutoff_includes_intraday_and_rejects_future():
    """观察日包含当天全部时间，但不能混入下一天。"""
    frame = pd.DataFrame({'x': [1, 2, 999]},
                         index=pd.to_datetime(['2024-01-02', '2024-01-02 15:00', '2024-01-03'], format='mixed'))
    assert mt.truncate_at(frame, '2024-01-02')['x'].tolist() == [1, 2]


def test_variance_decomposition_with_missing_and_unequal_groups():
    frame = pd.DataFrame([[1, 2, 5, 9], [np.nan, 3, 4, 7], [np.nan] * 4], columns=list('ABCD'))
    result = mt.dispersion_decomposition(frame, pd.Series(dict(A='x', B='x', C='x', D='y')))
    np.testing.assert_allclose(result['总方差'].iloc[:2],
                               (result['板块间'] + result['板块内']).iloc[:2])
    assert result.iloc[-1].isna().all()


def test_forward_labels_only_use_matured_horizon():
    returns = pd.DataFrame({'A': [.1, .2, .3, .4, .5]})
    labels = mt.forward_returns(returns, 2)
    assert labels.iloc[0, 0] == pytest.approx(1.2 * 1.3 - 1)
    assert labels.tail(2).isna().all().all()


def test_efficiency_zero_and_reversing_paths():
    values = pd.DataFrame({'直线': [.01] * 4, '零': [0.] * 4,
                            '折返': [.1, 1 / 1.1 - 1, .1, 1 / 1.1 - 1]})
    result = mt.path_efficiency(values, 4).iloc[-1]
    assert result['直线'] == pytest.approx(1)
    assert np.isnan(result['零'])
    assert result['折返'] == pytest.approx(0, abs=1e-14)


def test_seasonal_receipts_need_two_prior_years():
    series = pd.Series([10., 20., 15.], index=pd.to_datetime(['2022-09-01', '2023-09-01', '2024-09-01']))
    assert mt.seasonal_receipt_position(series) == .5
    assert np.isnan(mt.seasonal_receipt_position(series.iloc[1:]))


def test_pipeline_is_prefix_invariant(dataset):
    """更改截点后的价格与曲线，不得改变历史指标、权重或收益。"""
    cutoff = dataset.main_panel.index.get_level_values('timestamp').unique()[-35]
    config = mt.TrackingConfig(asof_date=str(cutoff.date()), receipt_products=('A',),
                               benchmark_excluded_products=())
    original = mt.build_report(config, dataset=dataset)
    modified = replace(dataset, main_panel=dataset.main_panel.copy(),
                       auxiliary={k: v.copy() for k, v in dataset.auxiliary.items()})
    after = modified.main_panel.index.get_level_values('timestamp') > cutoff
    modified.main_panel.loc[after, 'True_Return'] = -.7
    term = modified.auxiliary['term_structure']
    term.loc[term.index.get_level_values('timestamp') > cutoff, 'Close'] *= 17
    receipts = modified.auxiliary['warehouse_receipt']
    receipts.loc[receipts['trading_date'] > cutoff, 'receipt_quantity'] = 999999
    altered = mt.build_report(config, dataset=modified)
    for key in original.metrics:
        pd.testing.assert_frame_equal(original.metrics[key], altered.metrics[key])
    for name in original.runs:
        pd.testing.assert_frame_equal(original.runs[name].weights, altered.runs[name].weights)
        pd.testing.assert_frame_equal(original.runs[name].returns, altered.runs[name].returns)
    assert len(original.runs) == 22
    assert '验证通过' in mt.audit_report(original)
    assert original.end == cutoff


def test_normalized_and_direction_reuse_runner(dataset):
    """专题组装的记账结果与运行器公共run结果一致。"""
    values = dataset.main_panel['True_Return'].groupby(level='product').rolling(20).sum().droplevel(0)
    spec = replace(presets.tsgo_base_spec, name='复用校验', start=pd.Timestamp('2015-01-01').date(),
        rebalance=RebalanceConfig(1), risk=RiskConfig(60, 40), missing_return_policy='raise', sector_attribution_col='sector')
    run = mt.execute_benchmark(dataset, values, spec, name='复用校验', asset='商品', family='时序动量')
    expected = DiagnosticPortfolioExperimentRunner(
        DiagnosticSignal('复用校验', values, 'preprocessed', '时序动量'), dataset, spec).run()
    pd.testing.assert_frame_equal(run.returns, expected.portfolio_returns)
    pd.testing.assert_series_equal(run.artifacts.product_contributions, expected.product_contributions)
    pd.testing.assert_series_equal(run.artifacts.sector_attribution, expected.sector_attribution)
    pd.testing.assert_frame_equal(run.artifacts.direction_attribution, expected.direction_attribution)
    assert run.weights.index[-1] not in expected.turnover.index
    assert run.weights.index[-1] in run.returns.index


def test_missing_held_return_still_raises(dataset):
    values = pd.Series(1.0, index=dataset.main_panel.index)
    values.loc[(slice(None), 'B')] = -.5
    broken = replace(dataset, main_panel=dataset.main_panel.copy())
    dates = broken.main_panel.index.get_level_values('timestamp').unique()
    broken.main_panel.loc[(dates[-5], 'A'), 'True_Return'] = np.nan
    spec = replace(presets.tsgo_base_spec, name='缺失检查', start=pd.Timestamp('2015-01-01').date(),
                   rebalance=RebalanceConfig(1), risk=RiskConfig(60, 40), missing_return_policy='raise', sector_attribution_col='sector')
    with pytest.raises(ValueError, match='收益为缺失'):
        mt.execute_benchmark(broken, values, spec, name='缺失检查', asset='商品', family='测试')


def test_signal_mapping_and_exclusion_are_explicit(dataset):
    """方向保持缺失，连续保留幅度；基准排除不删市场观察。"""
    classes = dataset.auxiliary['classification'].copy()
    classes.loc[classes['product'] == 'A', 'product'] = 'SF'
    panel = dataset.main_panel.rename(index={'A': 'SF'}, level='product').sort_index()
    term = dataset.auxiliary['term_structure'].rename(index={'A': 'SF'}, level='product').sort_index()
    changed = replace(dataset, main_panel=panel,
        universe=Universe(dataset.universe.eligible.rename(index={'A': 'SF'}, level='product').sort_index(),
                          dataset.universe.exclude_reason.rename(index={'A': 'SF'}, level='product').sort_index()),
        auxiliary={**dataset.auxiliary, 'classification': classes, 'term_structure': term})
    report = mt.build_report(mt.TrackingConfig(asof_date='2015-08-01', receipt_products=('SF',)), dataset=changed)
    assert 'SF' in report.returns.columns
    assert 'SF' not in report.runs['商品·连续60'].weights.columns
    normalized = report.runs['商品·连续60'].signal
    direction = report.runs['商品·方向60'].signal
    pd.testing.assert_series_equal(np.sign(normalized), direction, check_names=False)
    assert normalized.isna().equals(direction.isna())


def test_weight_similarity_does_not_assign_zero_to_flat_portfolio():
    values = pd.DataFrame([[1, -1], [2, -2], [-1, 1], [0, 0]])
    result = mt.weight_similarity(values)
    assert result.iloc[0, 1] == pytest.approx(1)
    assert result.iloc[0, 2] == pytest.approx(-1)
    assert result.iloc[3].isna().all()




def test_pairwise_correlation_requires_complete_active_nonconstant_samples():
    """缺失、常数和未准入品种不伪造分散效果。"""
    dates = pd.bdate_range('2024-01-01', periods=8)
    values = pd.DataFrame({'A': np.arange(8.), 'B': -np.arange(8.), 'C': 1.}, index=dates)
    eligible = pd.DataFrame(True, index=dates, columns=values.columns)
    result = mt.mean_pair_correlation(values, eligible, 4)
    assert result.iloc[:3].isna().all()
    assert result.iloc[-1] == pytest.approx(-1)
    eligible.loc[dates[-1], 'B'] = False
    assert pd.isna(mt.mean_pair_correlation(values, eligible, 4).iloc[-1])


def test_notebook_keeps_chinese_and_lightweight_presentation():
    """防止原生命令管道编码回归，以及辅助计算泄漏到展示入口。"""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / 'research/notebooks/market_tracking/market_tracking.ipynb'
    book = json.loads(path.read_text(encoding='utf-8-sig'))
    text = '\n'.join(''.join(cell['source']) for cell in book['cells'])
    assert '市场跟踪：市场结构、风格机制与共同暴露' in text
    assert '波动率平方倒数' in text
    assert 'BENCHMARK_EXCLUDED_PRODUCTS = ("SF",)' in text
    plot_cells = [cell for cell in book['cells']
                  if cell['cell_type'] == 'code' and ''.join(cell['source']).startswith('mt.plot_')]
    assert len(plot_cells) == 20
    assert all(len(''.join(cell['source']).splitlines()) == 1 for cell in plot_cells)
    assert path.stat().st_size < 5_000_000
