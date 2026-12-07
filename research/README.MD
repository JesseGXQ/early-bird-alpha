# Research

`research/` 是依托项目基础设施开展探索性因子研究的工作区。它可以调用
`data/` 和 `factors/`，核心模块不得反向依赖本目录。

## 目录约定

```text
research/
├── experiments/   # 可重复执行的研究脚本与配置
├── notebooks/     # 交互探索与绘图
├── artifacts/     # 运行产物，原则上不纳入 Git
├── io.py          # 探索阶段的轻量结果导出器
└── presets.py     # 研究中常用设定的快捷方式
```

实验脚本、配置和结论应纳入 Git；Parquet、图片等生成结果写入
`artifacts/<experiment_id>/`。重要参数不得只保留在 notebook 变量中。

## 结果保存

公共入口 `save_evaluation_result()` 会根据返回类型选择导出器；也可直接调用：

- `save_coverage_result()`；
- `save_ic_result()`；
- `save_grouped_result()`；
- `save_regression_result()`；
- `save_hit_rate_result()`。

每个结果包都包含 `config.json`、`metadata.json`、结构化 Parquet/JSON 结果和
完整写入标记 `_SUCCESS`。时序结果中的分品种对象会合并为带 `product` 外层
索引的长表。`save_ic_result()` 可直接接收 `ic_details()` 返回的
`(IC, RankIC)` 元组，也兼容单个 IC 结果。

该导出器仅服务于探索阶段，不承担实验编排、缓存和数据指纹计算。正式评价
流水线建立后，可将其文件约定迁移至 `factors/storage.py`。

## 常用设定快捷方式

`research/presets.py` 收敛 notebook 里反复手写的数据侧样板代码
（数据引擎配置 → `DataFacade` → 品种池 → `DatasetSpec` → `ResearchDataset`）：

```python
from research.presets import (
    build_dataset, build_dataset_with_facade,
    MAIN_PANEL_AND_TERM_STRUCTURE,
)

dataset = build_dataset()                       # 默认品种池、默认研究区间、仅主面板
dataset = build_dataset(sources=MAIN_PANEL_AND_TERM_STRUCTURE)
dataset, facade = build_dataset_with_facade()   # 还需要 facade.rule_query 时
```

默认值（`DEFAULT_START_DATE`、`DEFAULT_EXCLUDED_PRODUCTS`、`DEFAULT_UNIVERSE`
等）只是调用参数的初始值，需要不同口径时在调用处覆盖，不要在 notebook 里
另存一份影子默认值。该模块只放设定，不放实验逻辑与结论。

## 市场跟踪专题

入口为 research/notebooks/market_tracking/market_tracking.ipynb，辅助代码集中于
research/experiments/market_tracking/support.py。先更新本地数据库，再在 Conda base
中从头运行；通过 ASOF_DATE 指定历史截止日，None 请求本地最新可用数据。
专题观察商品、股指和国债的市场结构、标准风格表现及持仓贡献，不自动更新数据，
也不保存逐次快照。完整运行的图表输出保存在 notebook 内。

连续归一化动量与纯方向动量使用相同组合规则。所有基准复用现有权重状态机与记账，
SF 的历史缺失收益通过显式基准排除清单处理，市场观察仍保留该品种；数据修复后可清空清单。
