# 协议化单因子研究（Momentum / RollYield / CurveSlope / ReceiptChange）

本目录是五份单因子 notebook 的**唯一协议源**与生成/执行工具。notebook 本身自包含
（所有代码都写在 `.ipynb` 里），这里只负责：

1. `protocols.py`：四份 `PROTOCAL` 与协议卡的文本、参数网格、对照因子；
2. `build_notebooks.py`：把协议渲染成 notebook（共享 43 个 cell 的结构，只替换配置）；
3. `execute_notebook.py`：在独立内核中执行，逐 cell 落盘；
4. `run_all.py`：按协议顺序串行执行五份 notebook，失败即停。

## 生成

```powershell
python research/experiments/single_factor_protocol/build_notebooks.py
```

输出覆盖 `research/notebooks/202611/` 下的：

- `momentum_factor.ipynb`
- `roll_yield_factor.ipynb`
- `curve_slope.ipynb`
- `receipt_change.ipynb`
- `open_interest_exhaustion.ipynb`

`--smoke` 会把持有期、相位数量压到最小并写入 `_smoke/`，只用于在正式长跑前验证
扫描 / walk-forward 代码路径。

## 执行

```powershell
python research/experiments/single_factor_protocol/run_all.py
```

单份执行：

```powershell
python research/experiments/single_factor_protocol/execute_notebook.py --notebook research/notebooks/202611/momentum_factor.ipynb
```

## 协议要点（与参考模板的差异）

- **参考变体**取库默认或模板口径，不取旧 notebook 的样本内最优；Momentum 的参考
  变体就是别的因子当控制变量时的对象，RollYield 同理。
- **对照因子冻结**：`roll_yield_near_dominant`（DTE 14–365，原值）与
  `momentum_15_volnorm`（波动率窗口 60/30）。RollYield 按协议不设参照因子，
  第 6 节只保留“不适用”的说明。
- **变体键自建**：`RollYieldFactor.name` 不含 DTE，同 combination 下会重名；所有中间
  结果用 `combination|dte|raw/norm` 之类的唯一键标识。
- **相位覆盖**：扫描与 walk-forward 的 anchor 都按 `linspace(0, h-1, n)` 均匀选取，
  不再用连续 offset 0..9（后者对 h>10 只覆盖周期前端）。
- **规则 B** 只在因子存在 `lookback` 参数时启用（Momentum / ReceiptChange）；
  RollYield / CurveSlope 协议只跑 A/C。
- **成本**：主口径单边 3 bp，压力档 1/3/5/8 bp；表 5.4 额外报告
  `Σ换手 / Σ总敞口` 与月度离散度，便于五个因子横比。
- **仓单数据守卫**：缺少 parquet 文件的品种（当前为 LI、SO）在取数前剔除并记录，
  避免 `get_warehouse_receipt_data_multiple_products` 直接报错。
- 协议哈希：`PROTOCOL_HASH` 由 `PROTOCAL` 序列化得到，改任何字段都会变。
