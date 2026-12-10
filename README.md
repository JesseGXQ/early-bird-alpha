<p align="center">
  <img src="docs/readme/assets/logo_2.png" alt="Early Bird Alpha logo" width=100">
</p>

<h1 align="center">Early Bird Alpha</h1>

<p align="center">
面向中国期货市场的多因子策略研究框架<br>
<sub>数据引擎 · 因子评价 · 组合实验 </sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/Data-1995%E2%80%932026-1f4e79" alt="Data">
  <img src="https://img.shields.io/badge/Tests-pytest-0A9EDC?logo=pytest&logoColor=white" alt="pytest">
  <img src="https://img.shields.io/badge/License-MIT-green" alt="MIT">
</p>

<p align="center">
  <sub>
    <a href="#一数据引擎">数据引擎</a> ·
    <a href="#二研究范例一条完整的因子证据链">研究范例</a> ·
    <a href="#三研究成果">研究成果</a> ·
    <a href="#四如何使用">如何使用</a> ·
    <a href="#五架构与组件">架构与组件</a>
  </sub>
</p>

<p align="center">
  <img src="docs/readme/assets/data_panel_prices.png" width="100%" alt="八个品种的后复权主力连续合约">
</p>
<p align="center">
  <sub><b>图 1</b> · 数据使用仓库自带 1995–2026 年日频快照</sub>
</p>

## 简介

Early Bird Alpha 是一个用 Python 构建的，面向中国期货市场的多因子研究框架，覆盖了「原始行情 → 清洗 → 换月拼接与复权 → 研究面板 → 因子 → 评价 → 组合实验」的完整研究链路。

主要涵盖：

- **数据**：6 家交易所、96 个品种、1995 年至今的日频快照，统一成一张可直接计算的面板；
- **因子**：因子定义、预处理、标签、IC / 分组 / 回归 / 命中率评价，全部是可组合的组件；
- **组合**：把单列信号按不同收获范式换成研究权重，输出净值、换手、成本、暴露与归因。


```mermaid
flowchart LR
    A["TICK / 1min 原始行情"] --> B["清洗 · 日历<br/>换月 · 复权"]
    B --> C[("db<br/>日频快照 / 规则库 / 仓单")]
    C --> D["ResearchDataset<br/>+ 动态品种池"]
    D --> E["因子 · 预处理 · 评价"]
    E --> F["组合实验<br/>净值 · 成本 · 归因"]

    classDef store fill:#eef3f9,stroke:#1f4e79,color:#1f4e79;
    classDef research fill:#f7f4fb,stroke:#8064a2,color:#4b3a6b;
    class C store;
    class E,F research;
```

<u>**仓库三类主要资产：框架基础设施 + 市场数据 + 研究成果。**</u>

## 一、数据引擎

入口 `DataFacade`，向下管理存储、规则、日历、换月与清洗，向上暴露四类数据：研究面板、事件流、期限结构、基本面。对外方法返回的数据类型基本都为 `pandas DataFrame`。

### 1.1 数据资产

| 数据资产 | 规模 |
| :--- | ---: |
| 日频合约快照 | **2,442,026** 行 / **11,097** 个合约 |
| 品种覆盖 | **96** 个，覆盖 CFFEX / CZCE / DCE / GFEX / INE / SHFE |
| 交易日覆盖 | **7,684** 个交易日，1995-04-17 ~ 2026-11-27 |
| 交易所仓单 | **2,675,499** 行 / **97** 个品种，2006 年起 |
| 规则库 | 99 份品种元数据 · 11,101 条合约注册 · 194 万条合约日状态 |
| (derived)换月表 | 96 张换月总表 + 96 份换月日历 |

### 1.2 统一入口

| 方法 | 返回 | 粒度 | 典型用途 |
| :--- | :--- | :--- | :--- |
| `get_historical_vector_multiple_products` | 主力连续面板，23 列 | 1min ~ 1d | 因子计算、研究回测 |
| `get_term_structure_data` | 全合约长表，7 列 | 日频 | 期限结构、展期收益 |
| `get_warehouse_receipt_data` | 仓单明细 / 品种聚合，20 列 | 日频 | 库存、交割压力 |
| `get_snapshot_stream` | 逐笔快照事件流 | tick | 事件驱动仿真 |
| `RuleQueryService` | 品种 / 合约 / 板块 / 日历 | — | 交易规则查询 |

### 1.3 主力连续合约面板

```python
from datetime import date

from data.facade import DataFacade

facade = DataFacade()
panel = facade.get_historical_vector_multiple_products(
    ['CU', 'RB', 'M', 'SR', 'AU', 'IF'],
    start_date=date(2024, 6, 3),
    end_date=date(2024, 6, 3),
)
```

`panel` 的索引是 `(trading_date, product)`，列里同时保留了拼接前后的信息（以 2024-06-03 为例）：

| product | Dominant_Contract | Adj_Close | Volume | OpenInterest | True_Return |
| :--- | :--- | ---: | ---: | ---: | ---: |
| AU | AU2408 | 482 | 219,911 | 177,030 | -0.0095 |
| CU | CU2407 | 101,630 | 170,336 | 186,521 | -0.0120 |
| I | I2409 | 2,270 | 362,898 | 390,908 | -0.0249 |
| IF | IF2406 | 4,966 | 59,654 | 119,208 | 0.0002 |
| M | M2409 | 8,619 | 1,228,971 | 1,973,553 | -0.0137 |
| MA | MA2409 | 1,834 | 870,373 | 830,050 | -0.0239 |
| RB | RB2410 | 4,233 | 1,508,167 | 1,806,122 | -0.0111 |
| SR | SR2409 | 3,689 | 519,181 | 372,833 | 0.0108 |

- `Dominant_Contract`：当日主力合约，换月由持仓量规则判定（见 `data/config/RolloverConfig`）；
- `Price_Gap` / `Adj_Factor`：换月跳空与复权因子；
- `Adj_Close`：后复权价格；
- `True_Return`：剔除换月跳空的真实收益率，用于构造因子模块的收益率标签。

### 1.4 期限结构

```python
curve = facade.get_term_structure_data(
    'CU', start_date=date(2024, 6, 3), end_date=date(2024, 6, 3))
```

长表索引是 `(trading_date, contract)`，每行一个合约：

| 合约 | 收盘价 | 主力 | 持仓量 | 成交量 | 剩余月数 | 最后交易日 |
| :--- | ---: | :---: | ---: | ---: | ---: | :--- |
| CU2406 | 81,280 | | 54,885 | 22,875 | 0.5 | 2024-06-17 |
| CU2407 | 81,510 | ● | 186,521 | 170,336 | 1.4 | 2024-07-15 |
| CU2408 | 81,740 | | 141,330 | 77,600 | 2.4 | 2024-08-15 |
| CU2409 | 81,900 | | 90,263 | 44,175 | 3.5 | 2024-09-18 |
| CU2410 | 82,080 | | 36,956 | 13,155 | 4.4 | 2024-10-15 |
| CU2411 | 82,180 | | 17,562 | 3,983 | 5.4 | 2024-11-15 |

<p align="center">
  <img src="docs/readme/assets/data_term_structure.png" width="100%" alt="CU 的期限结构曲线">
</p>
<p align="center">
  <sub><b>图 2</b> · 同一品种、不同年份的期限结构：2020 年 contango，2022 年 backwardation，2024 年回到 mild contango</sub>
</p>

由此数据，展期收益率、曲线斜率、近远月价差、主力-次主力切换都可以直接构造，不需要再碰底层快照。

### 1.5 交易所仓单

```python
receipts = facade.get_warehouse_receipt_data(
    'CU', start_date=date(2024, 6, 3), end_date=date(2024, 6, 5),
    aggregate=True)
```

| 交易日 | 仓单量 | 日变化 | 单位 |
| :--- | ---: | ---: | :--- |
| 2024-06-03 | 251,583 | +8,059 | 吨 |
| 2024-06-04 | 253,658 | +2,075 | 吨 |
| 2024-06-05 | 259,674 | +6,016 | 吨 |

`aggregate=False` 时返回仓库级明细（仓库、地区、品牌、等级、是否保税），`aggregate=True` 时按品种日聚合，并支持跨单位换算。

<p align="center">
  <img src="docs/readme/assets/data_receipts.png" width="100%" alt="CU 仓单与价格">
</p>
<p align="center">
  <sub><b>图 3</b> · 仓单是库存的日频代理变量：CU 仓单呈明显季节性，可与价格、展期收益对照构造库存类因子</sub>
</p>

## 二、研究范例：一条完整的因子证据链

下面的图全部来自
[`single_factor_research_standard_reorganized.ipynb`](research/notebooks/202611/single_factor_research_standard_reorganized.ipynb)，
以 `SignedOpenInterestChange`（有符号增仓）为示例因子，展示一份**单因子研究模板**：

```text
样本审计 → 因子描述 → 预测证据（IC / 回归 / 衰减）
→ 组合实验（绩效 / 换手 / 锚点 / 归因）
→ 互补性 → 参数扫描 / walk-forward → 结论
```

<p align="center">
  <img src="docs/readme/assets/research_universe.png" width="100%" alt="样本覆盖与动态品种池">
</p>
<p align="center">
  <sub><b>图 4</b> · 样本与品种池：96 个请求品种中 88 个进入主面板；动态准入按上市天数与流动性逐时点筛选，品种数从 2005 年的不足 10 个扩张到 70 个以上</sub>
</p>

<p align="center">
  <img src="docs/readme/assets/research_ic.png" width="100%" alt="IC 与 RankIC">
</p>
<p align="center">
  <sub><b>图 5</b> · 预测证据：CS 口径的滚动 252 日 IC / RankIC 与累计 IC；TS 口径分品种 IC 的截面分布</sub>
</p>

<p align="center">
  <img src="docs/readme/assets/research_ic_decay.png" width="100%" alt="IC 随期限衰减">
</p>
<p align="center">
  <sub><b>图 6</b> · 信息衰减：CS 的 ICIR 在约 10 个交易日见顶、约 20 个交易日转负，决定了调仓周期不宜超过两周</sub>
</p>

<p align="center">
  <img src="docs/readme/assets/research_nav.png" width="100%" alt="组合净值与回撤">
</p>
<p align="center">
  <sub><b>图 7</b> · 组合实验：CS（截面多空）与 TS（时序逆波动率 + 目标波动率）两种收获范式；蓝色为 gross，橙色为扣除 3bp 代理成本后的 proxy_net</sub>
</p>

<p align="center">
  <img src="docs/readme/assets/research_scan.png" width="100%" alt="参数扫描">
</p>
<p align="center">
  <sub><b>图 8</b> · 参数稳健性：lookback × horizon 的 proxy_net Sharpe（10 个调仓锚点均值）。TS 在中等回看区间相对稳定，CS 只有少数参数格为正</sub>
</p>

<p align="center">
  <img src="docs/readme/assets/research_walkforward.png" width="100%" alt="Walk-forward">
</p>
<p align="center">
  <sub><b>图 9</b> · 样本外：17 折 walk-forward，三种因子选择变体与固定参数基准；部分折为负，是样本外波动的正常表现</sub>
</p>

> ⚠️ 
> **组合实验模块输出的结果是诊断性组合表现，并非严谨的回测框架：不含真实成交、涨跌停无法成交、容量冲击、精确手续费、整数手数与保证金。成本是单一费率 × 换手的线性代理。**

## 三、研究成果 

不定期更新，可在此了解本项目研究进展。阅读 notebook 可了解本项目下各组件具体使用方法。

### 单因子策略

- [动量, MomentumFactor](research/notebooks/202611/momentum_factor.ipynb)
- [展期收益率, RollYieldFactor](research/notebooks/202611/roll_yield_factor.ipynb)
- [全曲线斜率, CurveSlope](research/notebooks/202611/curve_slope.ipynb)
- [仓单变化率, ReceiptChange](research/notebooks/202611/receipt_change.ipynb)
- [有符号增仓, SignedOpenInterestChange](research/notebooks/202611/signed_open_interest_change_single_factor_research_standard_mine.ipynb)
- [减仓衰竭, OpenInterestExhaustion](research/notebooks/202611/open_interest_exhaustion.ipynb)
- [季节性仓单稀缺, SeasonalReceiptScarcity](research/notebooks/202611/seasonal_receipt_scarcity.ipynb)

#### Momentum Conditionality 专题

- [初始思路文档——动量的条件性与可检验假设](<research/memo/20261208 动量的条件性与可检验假设.md>)

### 多因子策略

- [从单因子到两因子（动量 + 展期）的研究范本（带阅读笔记）](research/notebooks/202611/single-to-two-factor_research_standard.ipynb)

### 市场跟踪专题

- [期货市场结构与风格因子表现跟踪](research\notebooks\market_tracking\market_tracking.ipynb)
- [风格因子的板块归因跟踪](research/notebooks/market_tracking/style_sector_attribution.ipynb)

### 券商研报复现与检验



## 四、如何使用

### 1. 克隆项目

```powershell
git clone --depth 1 https://github.com/JesseGXQ/early-bird-alpha.git
cd early-bird-alpha
```

后续命令请从仓库根目录执行。`--depth 1` 只拉取最新一次提交；需要完整历史时再执行 `git fetch --unshallow`。

### 2. 创建环境

```powershell
conda env create -f environment.yml
conda activate early-bird-alpha
```

若环境已存在，更新依赖：

```powershell
conda env update -n early-bird-alpha -f environment.yml --prune
```

### 3. 运行 Quickstart

Quickstart 用一份截取自真实行情的小样本，完成「因子计算 → 评价 → 组合实验」的最小闭环：

```powershell
python examples/factor_quickstart.py
```

```text
Factor Quickstart
-----------------
Products: CU, AO, MA, LC, JD, EG, RM, B, PK, TF
Sample period: 2023-01-03 ~ 2024-12-31
Observations: 4598
Factor: momentum_10
Factor coverage: 100.00%
Joint coverage: 98.85%
Cross-Sectional Mean IC (5D forward-return label): 0.0193
Cross-Sectional Mean Rank IC (5D forward-return label): 0.0052
Portfolio: market_rank_ls, rebalance=5D, cost=3bp
Total return: 17.38%
CAGR: 8.72%
Sharpe: 1.022
NAV chart: <仓库路径>\examples\artifacts\factor_quickstart_nav.png
```

## 五、架构与组件

**模块依赖方向：**

```text
data ← factors ← strategy ← portfolio ← backtester ← executor ← account ← analytics
```

| 层 | 职责 | 入口 |
| :--- | :--- | :--- |
| `data` | 数据引擎：取数、规则、日历、换月、复权 | `data/facade.py` |
| `factors` | 因子研究：数据集、因子库、预处理、标签、评价、组合实验 | `factors/` |
| `strategy` | 策略层骨架（V1 最小实现） | `strategy/` |
| `portfolio` | 组合层骨架 | `portfolio/` |
| `backtester` | Bar 级最小闭环：事件 → 目标仓位 → 订单 → 成交 → 绩效 | `backtester/engine.py` |
| `executor` / `account` | 交易执行与账户骨架 | `executor/`、`account/` |
| `analytics` | 绩效分析与记录 | `analytics/` |
| `research` | 研究工作区：实验脚本与 notebook | `research/` |

`factors` 是目前最完整的模块，研究链路：

```text
DataFacade → ResearchDataset → DynamicUniverse → Factor.compute
→ PreprocessingPipeline → LabelBuilder → evaluation/*
→（可选）combination / diagnostic_portfolio → research/ 脚本
```

<details>
<summary><b>展开完整组件清单（20261125 版本）</b></summary>

#### `data`：数据引擎

| 组件 | 职责 | 入口 |
| --- | --- | --- |
| `DataFacade` | 按配置组装组件，提供向量、快照流、期限结构、仓单等取数方法。 | `data/facade.py` |
| `RuleQueryService` | 交易规则的只读查询接口，供研究侧查品种、合约与板块。 | `data/query_service.py` |
| `factory` / `config` | 组件装配工厂；换月、复权、抽样、路径等全部配置。 | `data/factory.py`、`data/config.py` |
| `ResearchFeed` | 输出单品种后复权主力连续合约，是向量化研究的主数据源。 | `data/feed/research_feed.py` |
| `SimulationFeed` | 以逐笔快照与事件流回放行情，供事件驱动仿真。 | `data/feed/simulation_feed.py` |
| `TermStructureFeed` | 输出全合约日频长表（主力标识、剩余到期日）。 | `data/feed/term_structure_feed.py` |
| `FundamentalFeed` | 仓单日报明细与品种日聚合。 | `data/feed/fundamental_feed.py` |
| `BarAggregator` | 按绝对累计交易分钟索引把 1min K 线降到低频，处理夜盘跨日。 | `data/feed/aggregator.py` |
| `FileLocator` / `BarLoader` | 按品种、合约、日期定位文件；读取 1min K 线并做 LRU 缓存。 | `data/storage/` |
| `DailySnapshotManager` | 单合约某日快照与涨跌停价。 | `data/storage/daily_snapshot_manager.py` |
| `TickLoaderFactory` | 逐块读取 TICK 文件，避免一次性载入内存。 | `data/storage/tick_loader.py` |
| `WarehouseReceiptLoader` | 读取仓单日报原始文件。 | `data/storage/warehouse_receipt_loader.py` |
| `RolloverDetector` / `ContinuousContractManager` | 生成换月日历、计算换月跳空、拼接主力连续合约。 | `data/stitching/stitching.py` |
| `ProductMetaManager` | 品种元数据：交易所、合约乘数、报价单位、交易时段。 | `data/rules/product_meta_manager.py` |
| `InstrumentRegistryManager` | 合约注册信息：上市日、到期日、交割月。 | `data/rules/instrument_registry_manager.py` |
| `InstrumentDailyStatusManager` | 合约日频状态：是否主力、保证金率、涨跌停价。 | `data/rules/instrument_daily_status_manager.py` |
| `ExchangeHolidayManager` / `ProductCalendar` | 交易所节假日；品种级日历与时段归属。 | `data/calendar/` |
| `CleaningPipeline` | 串接 Filter 加工原始 TICK / 1min 数据。 | `data/cleaning/cleaning_tick.py` |

#### `factors`：因子研究

| 组件 | 职责 | 入口 |
| --- | --- | --- |
| `ResearchDatasetBuilder` | 取数、校验 schema，产出统一研究面板。 | `factors/dataset.py` |
| `models` | 领域对象：`DatasetSpec`、`FactorResult`、`LabelSpec`、`HarvestProfile` 等。 | `factors/models.py` |
| `DynamicUniverse` | 逐时点生成品种池，并保留排除原因。 | `factors/universe.py` |
| `FactorDataBridge` | 按 `DataRequirement` 补取引擎未暴露的数据。 | `factors/bridge.py` |
| `presets` | 一键开局：默认品种池、数据集构建与 `DataFacade` 构造。 | `factors/presets.py` |
| `Factor` | 因子抽象基类：`name`、`data_requirements`、`compute` 与增量接口。 | `factors/library/base.py` |
| `basic` | 基础因子：`MomentumFactor`、`RollYieldFactor`、`CurveSlope`。 | `factors/library/basic.py` |
| `future_native` | 期货原生机制因子：期限结构、持仓、交割与仓单、结算、涨跌停、保证金、交易时段。 | `factors/library/others/future_native/` |
| `PreprocessingPipeline` | 串联缺失、缩尾、缩放、中性化、平滑、截断。 | `factors/preprocess/base.py` |
| `walk_forward` 工具 | 推进式拟合变换与正交化，避免未来信息泄漏。 | `factors/preprocess/orthogonalize.py` |
| `LabelBuilder` | 按 `LabelSpec` 构造前瞻收益、方向、波动率等标签。 | `factors/labels.py` |
| `evaluation/*` | 覆盖率、IC / Rank IC、分组收益、回归、命中率、多重检验校正。 | `factors/evaluation/` |
| `combination` | 等权、投票、排序、IC 加权、岭回归合成算子。 | `factors/combination.py` |
| `DiagnosticPortfolioExperimentRunner` | 单列信号 → 研究权重 → 收益、换手、成本、净值、归因。 | `factors/diagnostic_portfolio/experiment.py` |
| `profiles` | 六个中低频期货收获范式；V1 支持其中三个配方。 | `factors/profiles.py` |
| `scanning` | 参数网格扫描，输出候选参数 × 指标表。 | `factors/scanning.py` |
| `exploration.xray` | 探索期体检：缺失 / 异常值检查、分布与时序作图。 | `factors/exploration/xray.py` |

</details>

## 六、数据库

克隆后自动获得（见 `db/`）：

| 类别 | 内容 |
| :--- | :--- |
| 行情数据 | 合约日频快照（日频 K 线）；派生的换月日历与换月总表 |
| 交易规则 | 交易日历、交易所节假日、品种元数据、合约注册信息、合约日频状态、品种分类表 |
| 基本面 | 交易所仓单 |

最新日频 K 线截止至 2026-11-27。若有 Tushare API（2000 积分以上），可调用 `scripts/update_daily_snapshots.py` 更新数据。1 分钟 K 线与 TICK 级行情体积较大，未提交到 Git，克隆不自动获得。

## 七、测试

默认测试只依赖仓库代码和自带小样本，不含全量真实行情：

```powershell
python -m pytest
```

测试从仓库根目录运行；部分 data 测试依赖 gitignored 的真实数据文件，数据缺失时会跳过或失败。

## 八、开发文档

设计记录按日期归档在 `docs/Development Notes/` 和 `docs/Development Notes/others，供对本项目开发过程感兴趣的读者参阅。架构设计文档是代码写作方案的原始参考和学习资料，最终实现可能有所偏离。


## 九、关于作者

*2025 年毕业，2026 年 3 月起转型学习量化，边写基础设施边做研究。*

**为什么不用成熟平台，自己造轮子？** 理查德·费曼说过，"What I cannot create, I do not understand. Know how to solve every problem that has been solved." 我认为是这样，成熟平台隐藏了大量对研究重要的细节，严肃的学习者至少应该尝试去理解它们。

**代码是自己写的，还是 AI 写的？** 所有影响“研究可信度”的核心功能（数据引擎 + 因子模块）均由自己完成，或至少完成初版代码。工作流为 AI 教学、个人落地、AI 复核，以此学习研究框架并提升工程能力。保证研究全产业链持续自主可控。

**在求职吗？** 是的，偏好上海地区量化行业，不限资产类型。若您可提供工作机会，欢迎联系😊：`jesse_gan@foxmail.com`。

## 许可证

本项目源代码采用 [MIT License](LICENSE)。`db/` 中的行情和衍生数据不自动适用 MIT License，请遵循原始数据提供方的条款。
