"""``ic_details`` 截面 / 时序模式的回归测试。

覆盖点：
- 两种模式的 IC / RankIC 数值、汇总统计、ICIR 及年化 ICIR；
- 品种池、缺失值策略（drop / strict）与最小样本门槛；
- 各类 invalid_code（9/1/3/4/5）的判定与顺序；
- RankIC 的并列值（average）语义；
- 不完整面板（部分 timestamp-product 组合完全缺失）；
- 参数校验与 bootstrap 可复现性。

这些用例是后续性能重构的语义护栏：重构前后必须逐元素一致。
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from factors.evaluation.ic import (
    CSICEvaluationResults,
    TSICEvaluationResults,
    ic_details,
)


# ---------------------------------------------------------------------------
# 构造工具
# ---------------------------------------------------------------------------

def _panel(
    factor,
    label,
    universe=None,
    start: str = "2024-01-01",
) -> pd.DataFrame:
    """由 [timestamp][product] 二维列表构造评估面板。"""
    f = np.asarray(factor, dtype=float)
    l = np.asarray(label, dtype=float)
    assert f.shape == l.shape
    n_ts, n_prod = f.shape
    if universe is None:
        u = np.ones(f.shape, dtype=bool)
    else:
        u = np.asarray(universe, dtype=bool)
        assert u.shape == f.shape
    index = pd.MultiIndex.from_product(
        [
            pd.date_range(start, periods=n_ts, freq="D"),
            [f"p{i}" for i in range(n_prod)],
        ],
        names=["timestamp", "product"],
    )
    return pd.DataFrame(
        {
            "factor": f.reshape(-1),
            "label": l.reshape(-1),
            "universe": u.reshape(-1),
        },
        index=index,
    )


def _pearson(factor: np.ndarray, label: np.ndarray) -> float:
    """去掉缺失后计算 Pearson IC，作为独立参照实现。"""
    mask = ~np.isnan(factor) & ~np.isnan(label)
    f, l = factor[mask], label[mask]
    return float(stats.pearsonr(f, l).statistic)


def _spearman(factor: np.ndarray, label: np.ndarray) -> float:
    """去掉缺失后计算 Spearman（average 并列）IC，作为独立参照实现。"""
    mask = ~np.isnan(factor) & ~np.isnan(label)
    f, l = factor[mask], label[mask]
    return float(stats.spearmanr(f, l).statistic)


def _cs_expected(df: pd.DataFrame, rank: bool) -> pd.Series:
    """逐截面按品种池 + 缺失剔除后计算 IC 的参照实现。"""
    values = {}
    for ts, group in df.groupby(level="timestamp"):
        eligible = group.loc[group["universe"], ["factor", "label"]]
        values[ts] = (_spearman if rank else _pearson)(
            eligible["factor"].to_numpy(dtype=float),
            eligible["label"].to_numpy(dtype=float),
        )
    return pd.Series(values, dtype=float)


def _ts_expected(df: pd.DataFrame, rank: bool) -> pd.Series:
    """逐品种按品种池 + 缺失剔除后计算 IC 的参照实现。"""
    values = {}
    for prod, group in df.groupby(level="product"):
        eligible = group.loc[group["universe"], ["factor", "label"]]
        values[prod] = (_spearman if rank else _pearson)(
            eligible["factor"].to_numpy(dtype=float),
            eligible["label"].to_numpy(dtype=float),
        )
    return pd.Series(values, dtype=float)


def _assert_ic_series_equal(
    actual: pd.Series,
    expected: pd.Series,
    index_name: str,
) -> None:
    assert actual.index.name == index_name
    assert actual.name is None
    assert actual.dtype == np.float64
    assert actual.index.equals(expected.index)
    assert np.array_equal(actual.isna().to_numpy(), expected.isna().to_numpy())
    np.testing.assert_allclose(
        actual.to_numpy(dtype=float), expected.to_numpy(dtype=float),
        rtol=1e-12, atol=1e-12, equal_nan=True,
    )


# ---------------------------------------------------------------------------
# 截面模式
# ---------------------------------------------------------------------------

CS_FACTOR = [
    [1.0, 2.0, 3.0, 4.0, 5.0],
    [5.0, 4.0, 3.0, 2.0, 1.0],
    [0.0, 1.0, 2.0, 3.0, 4.0],
    [-1.0, 0.0, 1.0, 2.0, 3.0],
]
CS_LABEL = [
    [1.0, 2.0, 4.0, 3.0, 5.0],
    [1.0, 2.0, 3.0, 4.0, 5.0],
    [5.0, 4.0, 3.0, 2.0, 1.0],
    [2.0, 1.0, 0.0, -1.0, -2.0],
]


def test_cs_basic_values_and_statistics() -> None:
    df = _panel(CS_FACTOR, CS_LABEL)
    ic_result, rank_result = ic_details(
        df,
        mode="cross_sectional",
        label_horizon=2,
        min_observations=3,
        bs_reps=50,
    )

    assert isinstance(ic_result, CSICEvaluationResults)
    assert isinstance(rank_result, CSICEvaluationResults)
    assert ic_result.rank is False
    assert rank_result.rank is True

    expected_ic = _cs_expected(df, rank=False)
    expected_rank = _cs_expected(df, rank=True)
    _assert_ic_series_equal(ic_result.ic, expected_ic, "timestamp")
    _assert_ic_series_equal(rank_result.ic, expected_rank, "timestamp")

    # 汇总统计与 IC 序列本身一致
    summary = ic_result.ic_summary
    assert summary.n_valid == 4
    assert summary.mean == pytest.approx(expected_ic.mean())
    assert summary.std == pytest.approx(expected_ic.std(ddof=1))
    assert summary.positive_ratio == pytest.approx(
        float((expected_ic > 0).mean()))

    icir = expected_ic.mean() / expected_ic.std(ddof=1)
    assert ic_result.icir == pytest.approx(icir)
    assert ic_result.icir_annual == pytest.approx(icir * np.sqrt(252))

    # Newey-West 均值检验：默认滞后阶数 = label_horizon - 1
    nw = ic_result.newey_mean_test_results
    assert nw is not None
    assert nw.max_lags == 1
    assert nw.n_obs == 4
    assert nw.mean == pytest.approx(expected_ic.mean())
    assert nw.t_stat == pytest.approx(nw.mean / nw.standard_error)

    # circular block bootstrap：默认块长 = max(label_horizon, ceil(n**(1/3)))
    bs = ic_result.bootstrap_confidence_intervals
    assert bs is not None
    assert bs.seed == 42
    assert bs.reps == 50
    assert bs.confidence_level == 0.95
    assert bs.block_size == 2
    lower, upper = bs.confidence_intervals
    assert lower <= upper


def test_cs_metadata_schema() -> None:
    df = _panel(CS_FACTOR, CS_LABEL)
    result, _ = ic_details(
        df, mode="cross_sectional", label_horizon=2, min_observations=3,
        bs_reps=20,
    )
    meta = result.group_metadata
    assert meta.index.name == "timestamp"
    assert list(meta.columns) == [
        "n_eligible", "n_valid", "n_dropped", "invalid_code"]
    assert all(dtype == np.float64 for dtype in meta.dtypes)
    np.testing.assert_array_equal(meta["n_eligible"].to_numpy(), np.full(4, 5.0))
    np.testing.assert_array_equal(meta["n_valid"].to_numpy(), np.full(4, 5.0))
    np.testing.assert_array_equal(meta["n_dropped"].to_numpy(), np.zeros(4))
    assert meta["invalid_code"].isna().all()


def test_cs_universe_and_nan_drop() -> None:
    factor = [
        [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
        [6.0, 5.0, 4.0, 3.0, np.nan, 1.0],
        [1.0, 3.0, 2.0, 5.0, 4.0, 6.0],
    ]
    label = [
        [1.0, np.nan, 3.0, 4.0, 5.0, 6.0],
        [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
        [6.0, 4.0, 5.0, 2.0, 3.0, 1.0],
    ]
    universe = [
        [True, True, True, True, False, False],
        [True, True, True, True, True, False],
        [True, False, False, True, True, True],
    ]
    df = _panel(factor, label, universe)

    result, rank_result = ic_details(
        df, mode="cross_sectional", label_horizon=1, min_observations=3,
        bs_reps=20,
    )

    _assert_ic_series_equal(result.ic, _cs_expected(df, False), "timestamp")
    _assert_ic_series_equal(rank_result.ic, _cs_expected(df, True), "timestamp")

    meta = result.group_metadata
    np.testing.assert_array_equal(meta["n_eligible"].to_numpy(), [4, 5, 4])
    np.testing.assert_array_equal(meta["n_valid"].to_numpy(), [3, 4, 4])
    np.testing.assert_array_equal(meta["n_dropped"].to_numpy(), [1, 1, 0])
    assert meta["invalid_code"].isna().all()
    assert result.ic.notna().all()


def test_cs_nan_policy_strict_invalidates_whole_group() -> None:
    factor = [
        [1.0, 2.0, np.nan, 4.0, 5.0],
        [1.0, 2.0, 3.0, 4.0, 5.0],
    ]
    label = [
        [1.0, 2.0, 3.0, 4.0, 5.0],
        [5.0, 4.0, 3.0, 2.0, 1.0],
    ]
    df = _panel(factor, label)

    result, _ = ic_details(
        df, mode="cross_sectional", label_horizon=1, min_observations=3,
        nan_policy="strict", bs_reps=20,
    )

    meta = result.group_metadata
    first = meta.iloc[0]
    assert first["invalid_code"] == 1
    assert np.isnan(first["n_valid"])
    assert np.isnan(first["n_dropped"])
    assert np.isnan(result.ic.iloc[0])
    # 无缺失的第二截面正常计算
    assert np.isnan(meta.iloc[1]["invalid_code"])
    assert result.ic.iloc[1] == pytest.approx(
        _cs_expected(df.iloc[5:], False).iloc[0])


def test_cs_invalid_codes() -> None:
    # 5 个截面，4 个品种；min_observations=3
    factor = [
        [1.0, 2.0, 3.0, 4.0],   # t0: 品种池为空 -> 9
        [1.0, 2.0, 3.0, 4.0],   # t1: 仅 2 个品种入池 -> 3
        [2.0, 2.0, 2.0, 2.0],   # t2: factor 单值 -> 4
        [1.0, 2.0, 3.0, 4.0],   # t3: label 单值 -> 5
        [1.0, 2.0, 4.0, 3.0],   # t4: 正常
    ]
    label = [
        [1.0, 2.0, 3.0, 4.0],
        [1.0, 2.0, 3.0, 4.0],
        [1.0, 2.0, 3.0, 4.0],
        [7.0, 7.0, 7.0, 7.0],
        [4.0, 1.0, 3.0, 2.0],
    ]
    universe = [
        [False, False, False, False],
        [True, True, False, False],
        [True, True, True, True],
        [True, True, True, True],
        [True, True, True, True],
    ]
    df = _panel(factor, label, universe)

    result, _ = ic_details(
        df, mode="cross_sectional", label_horizon=1, min_observations=3,
        bs_reps=20,
    )

    meta = result.group_metadata
    np.testing.assert_array_equal(
        meta["invalid_code"].to_numpy(dtype=float),
        [9.0, 3.0, 4.0, 5.0, np.nan],
    )
    np.testing.assert_array_equal(
        meta["n_eligible"].to_numpy(dtype=float), [0.0, 2.0, 4.0, 4.0, 4.0],
    )
    np.testing.assert_array_equal(
        meta["n_valid"].to_numpy(dtype=float),
        [np.nan, 2.0, 4.0, 4.0, 4.0],
    )
    np.testing.assert_array_equal(
        meta["n_dropped"].to_numpy(dtype=float),
        [np.nan, 0.0, 0.0, 0.0, 0.0],
    )
    assert result.ic.iloc[:4].isna().all()
    assert result.ic.iloc[4] == pytest.approx(
        _cs_expected(df.iloc[16:], False).iloc[0])


def test_cs_rank_ic_uses_average_ties() -> None:
    factor = [[1.0, 1.0, 2.0, 2.0, 3.0, 3.0]]
    label = [[10.0, 20.0, 20.0, 30.0, 40.0, 40.0]]
    df = _panel(factor, label)

    _, rank_result = ic_details(
        df, mode="cross_sectional", label_horizon=1, min_observations=3,
        bs_reps=20,
    )

    expected = _spearman(
        np.asarray(factor, dtype=float).reshape(-1),
        np.asarray(label, dtype=float).reshape(-1),
    )
    assert rank_result.ic.iloc[0] == pytest.approx(expected, rel=1e-12)

    # 与 method='first'（fast_cs_ic 的并列处理）结果不同，确保本用例
    # 能区分两种并列语义。
    first = (
        pd.Series(factor[0], dtype=float).rank(method="first")
        .corr(pd.Series(label[0], dtype=float).rank(method="first"))
    )
    assert rank_result.ic.iloc[0] != pytest.approx(first, rel=1e-6)


def test_cs_all_groups_invalid_returns_empty_statistics() -> None:
    factor = [[1.0, 2.0, 3.0, 4.0], [4.0, 3.0, 2.0, 1.0]]
    label = [[1.0, 2.0, 3.0, 4.0], [4.0, 3.0, 2.0, 1.0]]
    df = _panel(factor, label)

    result, _ = ic_details(
        df, mode="cross_sectional", label_horizon=1, min_observations=10,
        bs_reps=20,
    )

    assert result.ic.isna().all()
    assert result.ic_summary.n_valid == 0
    assert np.isnan(result.ic_summary.mean)
    assert np.isnan(result.ic_summary.std)
    assert np.isnan(result.ic_summary.positive_ratio)
    assert np.isnan(result.icir)
    assert np.isnan(result.icir_annual)
    assert result.newey_mean_test_results is None
    assert result.bootstrap_confidence_intervals is None


def test_cs_se_hac_adjustment() -> None:
    df = _panel(CS_FACTOR, CS_LABEL)
    result, _ = ic_details(
        df, mode="cross_sectional", label_horizon=2, min_observations=3,
        adjust_method="se_HAC", annualization_factor=252, bs_reps=20,
    )
    nw = result.newey_mean_test_results
    assert nw is not None
    expected = (
        nw.mean / nw.standard_error * np.sqrt(252 / result.ic_summary.n_valid)
    )
    assert result.icir_annual == pytest.approx(expected)


def test_cs_bootstrap_options_are_honoured_and_reproducible() -> None:
    df = _panel(CS_FACTOR, CS_LABEL)
    kwargs = dict(
        mode="cross_sectional", label_horizon=2, min_observations=3,
        bs_block_size=3, bs_seed=7, bs_reps=100,
    )
    first, _ = ic_details(df, **kwargs)
    second, _ = ic_details(df, **kwargs)

    bs = first.bootstrap_confidence_intervals
    assert bs is not None
    assert bs.block_size == 3
    assert bs.seed == 7
    assert bs.reps == 100
    assert bs.confidence_intervals == pytest.approx(
        second.bootstrap_confidence_intervals.confidence_intervals)


def test_cs_ragged_panel_matches_manual_computation() -> None:
    df = _panel(CS_FACTOR, CS_LABEL)
    # 删除部分 (timestamp, product) 组合，模拟品种未上市
    drop_labels = [("2024-01-01", "p0"), ("2024-01-02", "p3")]
    ragged = df.drop(index=pd.MultiIndex.from_tuples(
        drop_labels, names=["timestamp", "product"]))

    result, _ = ic_details(
        ragged, mode="cross_sectional", label_horizon=1, min_observations=2,
        bs_reps=20,
    )

    _assert_ic_series_equal(result.ic, _cs_expected(ragged, False), "timestamp")
    meta = result.group_metadata
    np.testing.assert_array_equal(meta["n_eligible"].to_numpy(), [4, 4, 5, 5])


# ---------------------------------------------------------------------------
# 时序模式
# ---------------------------------------------------------------------------

TS_FACTOR = [
    [1.0, 5.0, 0.0],
    [2.0, 4.0, 1.0],
    [3.0, 3.0, 2.0],
    [4.0, 2.0, 3.0],
    [5.0, 1.0, 4.0],
]
TS_LABEL = [
    [1.0, 2.0, 3.0],
    [2.0, 3.0, 2.0],
    [4.0, 1.0, 1.0],
    [3.0, 4.0, 4.0],
    [5.0, 5.0, 5.0],
]


def test_ts_basic_values_and_types() -> None:
    df = _panel(TS_FACTOR, TS_LABEL)
    ic_result, rank_result = ic_details(
        df, mode="time_series", label_horizon=1, min_observations=3,
    )

    assert isinstance(ic_result, TSICEvaluationResults)
    assert isinstance(rank_result, TSICEvaluationResults)
    assert ic_result.rank is False
    assert rank_result.rank is True

    _assert_ic_series_equal(ic_result.ic, _ts_expected(df, False), "product")
    _assert_ic_series_equal(rank_result.ic, _ts_expected(df, True), "product")

    meta = ic_result.group_metadata
    assert meta.index.name == "product"
    assert list(meta.columns) == [
        "n_eligible", "n_valid", "n_dropped", "invalid_code"]
    assert all(dtype == np.float64 for dtype in meta.dtypes)
    np.testing.assert_array_equal(meta["n_eligible"].to_numpy(), np.full(3, 5.0))
    np.testing.assert_array_equal(meta["n_valid"].to_numpy(), np.full(3, 5.0))
    np.testing.assert_array_equal(meta["n_dropped"].to_numpy(), np.zeros(3))
    assert meta["invalid_code"].isna().all()

    summary = ic_result.ic_summary
    expected = _ts_expected(df, False)
    assert summary.n_valid == 3
    assert summary.mean == pytest.approx(expected.mean())
    assert summary.std == pytest.approx(expected.std(ddof=1))


def test_ts_universe_and_nan_drop() -> None:
    factor = [
        [1.0, 5.0, 0.0],
        [np.nan, 4.0, 1.0],
        [3.0, np.nan, 2.0],
        [4.0, 2.0, 3.0],
        [5.0, 1.0, 4.0],
    ]
    label = [
        [1.0, 2.0, 3.0],
        [2.0, 3.0, 2.0],
        [4.0, 1.0, 1.0],
        [3.0, 4.0, 4.0],
        [5.0, 5.0, 5.0],
    ]
    universe = [
        [True, True, True],
        [True, True, True],
        [True, True, False],
        [True, True, True],
        [True, True, True],
    ]
    df = _panel(factor, label, universe)

    result, rank_result = ic_details(
        df, mode="time_series", label_horizon=1, min_observations=3,
    )

    _assert_ic_series_equal(result.ic, _ts_expected(df, False), "product")
    _assert_ic_series_equal(rank_result.ic, _ts_expected(df, True), "product")

    meta = result.group_metadata
    np.testing.assert_array_equal(meta["n_eligible"].to_numpy(), [5, 5, 4])
    np.testing.assert_array_equal(meta["n_valid"].to_numpy(), [4, 4, 4])
    np.testing.assert_array_equal(meta["n_dropped"].to_numpy(), [1, 1, 0])
    assert meta["invalid_code"].isna().all()


def test_ts_invalid_codes() -> None:
    factor = [
        [1.0, 1.0, 2.0, 1.0],
        [2.0, 2.0, 2.0, 2.0],
        [3.0, 3.0, 2.0, 3.0],
        [4.0, np.nan, 2.0, 4.0],
        [5.0, 5.0, 2.0, 5.0],
    ]
    label = [
        [1.0, 1.0, 1.0, 9.0],
        [2.0, 2.0, 2.0, 9.0],
        [3.0, 3.0, 2.0, 9.0],
        [4.0, 4.0, 2.0, 9.0],
        [5.0, 5.0, 2.0, 9.0],
    ]
    universe = [
        [False, True, True, True],
        [False, True, True, True],
        [False, True, True, True],
        [False, True, True, True],
        [False, True, True, True],
    ]
    df = _panel(factor, label, universe)

    result, _ = ic_details(
        df, mode="time_series", label_horizon=1, min_observations=5,
    )

    meta = result.group_metadata
    np.testing.assert_array_equal(
        meta["invalid_code"].to_numpy(dtype=float),
        [9.0, 3.0, 4.0, 5.0],
    )
    np.testing.assert_array_equal(
        meta["n_eligible"].to_numpy(dtype=float), [0.0, 5.0, 5.0, 5.0])
    assert result.ic.isna().all()


# ---------------------------------------------------------------------------
# 参数校验
# ---------------------------------------------------------------------------

def test_validation_errors() -> None:
    df = _panel([[1.0, 2.0], [2.0, 1.0]], [[1.0, 2.0], [2.0, 1.0]])
    base = dict(mode="cross_sectional", label_horizon=1, min_observations=2)

    with pytest.raises(ValueError):
        ic_details(df, **{**base, "mode": "both"})
    with pytest.raises(ValueError):
        ic_details(df, nan_policy="ignore", **base)
    with pytest.raises(ValueError):
        ic_details(df, **{**base, "min_observations": 1})
    with pytest.raises(ValueError):
        ic_details(df, **{**base, "label_horizon": 0})
    with pytest.raises(ValueError):
        ic_details(df, **{**base, "annualization_factor": 0})
    with pytest.raises(ValueError):
        ic_details(df, **{**base, "adjust_method": "bogus"})


def test_ic_and_rank_ic_results_do_not_share_metadata() -> None:
    df = _panel(CS_FACTOR, CS_LABEL)
    ic_result, rank_result = ic_details(
        df, mode="cross_sectional", label_horizon=2, min_observations=3,
        bs_reps=20,
    )
    assert ic_result.group_metadata is not rank_result.group_metadata
    ic_result.group_metadata.iloc[0, 0] = -1.0
    assert rank_result.group_metadata.iloc[0, 0] == 5.0


def test_does_not_mutate_input() -> None:
    df = _panel(CS_FACTOR, CS_LABEL)
    original = df.copy(deep=True)
    ic_details(df, mode="cross_sectional", label_horizon=2,
               min_observations=3, bs_reps=20)
    ic_details(df, mode="time_series", label_horizon=2,
               min_observations=3)
    pd.testing.assert_frame_equal(df, original)
