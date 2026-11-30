"""覆盖率统计及输入契约测试。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from factors.evaluation.coverage import coverage_stats


COLUMNS = [
    "eligible_count", "out_of_universe_count", "factor_valid_count",
    "label_valid_count", "joint_valid_count", "factor_coverage",
    "label_coverage", "joint_coverage", "factor_only_missing_count",
    "label_only_missing_count", "both_missing_count",
]


@pytest.fixture
def panel() -> pd.DataFrame:
    """首日包含四种缺失组合，次日全部池外，末日检查零值和无穷。"""
    index = pd.MultiIndex.from_product(
        [pd.date_range("2026-01-01", periods=3), ["A", "B", "C", "D"]],
        names=["timestamp", "product"],
    )
    return pd.DataFrame(
        {
            "factor": [1, np.nan, 2, np.nan, 1, 2, 3, 4, 0, np.inf, -np.inf, np.nan],
            "label": [1, 2, np.nan, np.nan, 1, 2, 3, 4, 0, -np.inf, 1, np.nan],
            "universe": [True] * 4 + [False] * 4 + [True, True, False, False],
        },
        index=index,
    )


@pytest.fixture
def expected() -> dict[str, pd.DataFrame]:
    """使用人工计数约束全部输出指标，避免复刻生产实现。"""
    return {
        "overall": pd.DataFrame(
            [[6, 6, 4, 4, 3, 2 / 3, 2 / 3, 0.5, 1, 1, 1]],
            columns=COLUMNS, dtype="float64",
        ),
        "by_timestamp": pd.DataFrame(
            [
                [4, 0, 2, 2, 1, 0.5, 0.5, 0.25, 1, 1, 1],
                [0, 4, 0, 0, 0, np.nan, np.nan, np.nan, 0, 0, 0],
                [2, 2, 2, 2, 2, 1, 1, 1, 0, 0, 0],
            ],
            index=pd.date_range("2026-01-01", periods=3, name="timestamp"),
            columns=COLUMNS, dtype="float64",
        ),
        "by_product": pd.DataFrame(
            [
                [2, 1, 2, 2, 2, 1, 1, 1, 0, 0, 0],
                [2, 1, 1, 2, 1, 0.5, 1, 0.5, 1, 0, 0],
                [1, 2, 1, 0, 0, 1, 0, 0, 0, 1, 0],
                [1, 2, 0, 0, 0, 0, 0, 0, 0, 0, 1],
            ],
            index=pd.Index(["A", "B", "C", "D"], name="product"),
            columns=COLUMNS, dtype="float64",
        ),
    }


def test_statistics_match_manual_counts_and_do_not_modify_input(panel, expected):
    original = panel.copy(deep=True)
    result = coverage_stats(panel)

    assert list(result) == ["overall", "by_timestamp", "by_product"]
    for name, table in expected.items():
        pd.testing.assert_frame_equal(result[name], table, check_freq=False)
    pd.testing.assert_frame_equal(panel, original)


@pytest.mark.parametrize("variant", ["shuffled", "duplicate_rows", "nullable", "extra_column", "swapped_levels"])
def test_supported_input_variants_preserve_statistics(panel, expected, variant):
    if variant == "shuffled":
        panel = panel.sample(frac=1, random_state=42)
    elif variant == "duplicate_rows":
        panel = pd.concat([panel, panel])
        for table in expected.values():
            counts = [column for column in COLUMNS if column.endswith("_count")]
            table[counts] *= 2
    elif variant == "nullable":
        panel = panel.astype({"universe": "boolean", "factor": "Float64", "label": "Float64"})
    elif variant == "extra_column":
        panel["unused"] = "忽略的附加列"
    elif variant == "swapped_levels":
        panel = panel.swaplevel()

    result = coverage_stats(panel)
    for name, table in expected.items():
        pd.testing.assert_frame_equal(result[name], table, check_freq=False)


@pytest.mark.parametrize("all_missing", [False, True])
def test_all_outside_universe_has_zero_counts_and_nan_rates(panel, all_missing):
    panel["universe"] = False
    if all_missing:
        panel[["factor", "label"]] = np.nan
    result = coverage_stats(panel)

    for table in result.values():
        assert table.filter(like="coverage").isna().all().all()
        counts = table.filter(like="_count").drop(columns="out_of_universe_count")
        assert counts.eq(0).all().all()
    assert result["overall"].iloc[0]["out_of_universe_count"] == len(panel)
    assert result["by_timestamp"]["out_of_universe_count"].eq(4).all()
    assert result["by_product"]["out_of_universe_count"].eq(3).all()


def test_unobserved_product_category_is_preserved(panel):
    panel.index = pd.MultiIndex.from_arrays(
        [
            panel.index.get_level_values("timestamp"),
            pd.Categorical(
                panel.index.get_level_values("product"),
                categories=["A", "B", "C", "D", "E"],
            ),
        ],
        names=["timestamp", "product"],
    )
    products = coverage_stats(panel)["by_product"]
    assert products.index.tolist() == ["A", "B", "C", "D", "E"]
    assert products.loc["E"].filter(like="_count").eq(0).all()
    assert products.loc["E"].filter(like="coverage").isna().all()


def test_empty_input_is_rejected(panel):
    with pytest.raises(ValueError, match="df 不能为空"):
        coverage_stats(panel.iloc[:0])


@pytest.mark.parametrize("missing", [None, np.nan, pd.NA])
def test_missing_universe_is_rejected(panel, missing):
    panel["universe"] = panel["universe"].astype(object)
    panel.iloc[0, panel.columns.get_loc("universe")] = missing
    with pytest.raises(ValueError, match="universe 不能包含缺失值"):
        coverage_stats(panel)


def test_missing_nullable_boolean_is_rejected(panel):
    panel["universe"] = panel["universe"].astype("boolean")
    panel.iloc[0, panel.columns.get_loc("universe")] = pd.NA
    with pytest.raises(ValueError, match="universe 不能包含缺失值"):
        coverage_stats(panel)


@pytest.mark.parametrize("value", [0, 1, "True", "False", "", 2.0])
def test_non_boolean_universe_is_rejected(panel, value):
    panel["universe"] = value
    with pytest.raises(TypeError, match="universe 必须是布尔列"):
        coverage_stats(panel)


@pytest.mark.parametrize("level", ["timestamp", "product"])
def test_missing_index_value_is_rejected(panel, level):
    arrays = [panel.index.get_level_values(name).tolist() for name in panel.index.names]
    arrays[panel.index.names.index(level)][0] = None
    panel.index = pd.MultiIndex.from_arrays(arrays, names=panel.index.names)
    with pytest.raises(ValueError, match="df.index 不能包含缺失值"):
        coverage_stats(panel)


@pytest.mark.parametrize("column", ["factor", "label", "universe"])
def test_missing_required_column_is_rejected(panel, column):
    with pytest.raises(ValueError, match="df 缺少必需列"):
        coverage_stats(panel.drop(columns=column))


def test_duplicate_column_is_rejected(panel):
    with pytest.raises(ValueError, match="df 的列名必须唯一"):
        coverage_stats(pd.concat([panel, panel[["factor"]]], axis=1))


def test_non_dataframe_is_rejected():
    with pytest.raises(TypeError, match="df 必须是 pandas DataFrame"):
        coverage_stats(None)


def test_flat_index_is_rejected(panel):
    with pytest.raises(TypeError, match="df.index 必须是 MultiIndex"):
        coverage_stats(panel.reset_index(drop=True))


@pytest.mark.parametrize("names", [[None, None], ["timestamp", "asset"], ["timestamp", "timestamp"]])
def test_missing_or_ambiguous_index_level_name_is_rejected(panel, names):
    panel.index = panel.index.set_names(names)
    with pytest.raises(ValueError, match="唯一命名的 timestamp 和 product"):
        coverage_stats(panel)
