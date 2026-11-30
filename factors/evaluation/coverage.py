"""覆盖率统计。"""
from __future__ import annotations

import numpy as np
import pandas as pd

# 缺失原因由因子计算、预处理和标签计算等上游模块记录，本模块只统计覆盖率。
_COVERAGE_COLUMNS = [
    "eligible_count",
    "out_of_universe_count",
    "factor_valid_count",
    "label_valid_count",
    "joint_valid_count",
    "factor_coverage",
    "label_coverage",
    "joint_coverage",
    "factor_only_missing_count",
    "label_only_missing_count",
    "both_missing_count",
]


def _coverage_stats_from_counts(counts: pd.DataFrame) -> pd.DataFrame:
    """根据五个基础计数推导缺失计数及覆盖率，统一输出列顺序与类型。"""
    result = counts.astype("float64")
    eligible = result["eligible_count"]
    factor_valid = result["factor_valid_count"]
    label_valid = result["label_valid_count"]
    joint_valid = result["joint_valid_count"]

    result["factor_only_missing_count"] = label_valid - joint_valid
    result["label_only_missing_count"] = factor_valid - joint_valid
    result["both_missing_count"] = (
        eligible - factor_valid - label_valid + joint_valid
    )

    # 没有池内样本的组仍保留计数，覆盖率记为 NaN。
    denominator = eligible.where(eligible.ne(0), np.nan)
    result["factor_coverage"] = factor_valid / denominator
    result["label_coverage"] = label_valid / denominator
    result["joint_coverage"] = joint_valid / denominator
    return result[_COVERAGE_COLUMNS]


def coverage_stats(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """计算总体、按交易日和按品种分组的覆盖率统计。

    Parameters
    ----------
    df : pd.DataFrame
        非空数据表，必须包含唯一命名的 ``factor``、``label`` 和
        ``universe`` 列；允许包含其他列。索引必须是包含 ``timestamp``
        和 ``product`` 两个命名层级的 MultiIndex，所有索引层均不允许
        缺失值。``universe`` 必须是布尔类型，且不能包含缺失值。
        因子和标签使用 ``notna()`` 判断有效性，零值及正负无穷均有效。

    Returns
    -------
    dict[str, pd.DataFrame]
        ``overall``、``by_timestamp``、``by_product`` 三张统计表，
        每张表包含 11 个 float64 指标列。分组索引按升序排列，分类索引
        保留未观测类别。池内样本数为零时，三项覆盖率均为 NaN。

    Raises
    ------
    TypeError
        输入不是 DataFrame、索引不是 MultiIndex，或 universe 非布尔类型。
    ValueError
        输入为空、必需列或索引层不合要求，或 universe、索引存在缺失值。
    """
    if not isinstance(df, pd.DataFrame):
        raise TypeError("df 必须是 pandas DataFrame。")
    if df.empty:
        raise ValueError("df 不能为空。")
    if not df.columns.is_unique:
        raise ValueError("df 的列名必须唯一。")
    missing_columns = [
        column for column in ("factor", "label", "universe")
        if column not in df.columns
    ]
    if missing_columns:
        raise ValueError(f"df 缺少必需列: {missing_columns}。")
    if not isinstance(df.index, pd.MultiIndex):
        raise TypeError("df.index 必须是 MultiIndex。")
    if any(df.index.names.count(name) != 1 for name in ("timestamp", "product")):
        raise ValueError("df.index 必须包含唯一命名的 timestamp 和 product 层级。")
    # MultiIndex 用编码 -1 表示缺失，避免展开索引或构造整张索引数据表。
    if any((codes == -1).any() for codes in df.index.codes):
        raise ValueError("df.index 不能包含缺失值。")

    universe = df["universe"]
    if universe.isna().any():
        raise ValueError("universe 不能包含缺失值。")
    if not pd.api.types.is_bool_dtype(universe.dtype):
        raise TypeError("universe 必须是布尔列，只允许 True/False。")

    # 逐行条件只计算一次，转换为布尔数组后避免重复的 Series 对齐与包装。
    eligible = universe.to_numpy(dtype=bool)
    factor_valid = df["factor"].notna().to_numpy(dtype=bool)
    label_valid = df["label"].notna().to_numpy(dtype=bool)
    masks = pd.DataFrame(
        {
            "eligible_count": eligible,
            "out_of_universe_count": ~eligible,
            "factor_valid_count": eligible & factor_valid,
            "label_valid_count": eligible & label_valid,
            "joint_valid_count": eligible & factor_valid & label_valid,
        },
        index=df.index,
    )

    # 使用内置求和，避免对每个交易日、品种执行 Python 回调。
    return {
        "overall": _coverage_stats_from_counts(masks.sum().to_frame().T),
        "by_timestamp": _coverage_stats_from_counts(
            masks.groupby(level="timestamp", sort=True, observed=False).sum()
        ),
        "by_product": _coverage_stats_from_counts(
            masks.groupby(level="product", sort=True, observed=False).sum()
        ),
    }


if __name__ == "__main__":
    # 非空示例：包含因子缺失、标签缺失和池外样本。
    index = pd.MultiIndex.from_product(
        [pd.date_range("2026-01-01", periods=2), ["CU", "RB"]],
        names=["timestamp", "product"],
    )
    df = pd.DataFrame(
        {
            "factor": [1.0, np.nan, 2.0, 3.0],
            "label": [0.1, 0.2, np.nan, 0.3],
            "universe": [True, True, True, False],
        },
        index=index,
    )
    for name, table in coverage_stats(df).items():
        print(f"{name}:\n{table}\n")
