"""四个单因子研究的协议配置（唯一协议源）。

本模块只定义"研究协议"，不包含任何分析逻辑。`build_notebooks.py` 读取
这里的配置，渲染出四份结构完全一致、内容各自自包含的 notebook。

设计约定
--------
- 参考变体一律取库默认口径或既有模板口径，**不取旧 notebook 的样本内最优**；
  旧 notebook 只用于确认参数网格覆盖了合理区间。
- `controls` 中的参数是跨 notebook 冻结的：Momentum 的参考变体就是别的因子
  当控制变量时的对象，RollYield 同理。
- `asset_classes='all'` 表示保留金融期货；商品口径在配置里显式排除
  `financial`，不在分析 cell 里暗改。
"""

from __future__ import annotations

import pprint
from typing import Any

# ============================================================
# 跨因子冻结的公共协议
# ============================================================

COMMON_PROTOCOL: dict[str, Any] = {
    'version': '2.0',

    # ---- 数据窗口与样本 ----
    'start_date': '2000-01-01',
    'end_date': '2024-12-31',
    'research_start': '2005-01-01',
    'first_test_year': 2008,
    'last_test_year': 2024,
    'data_sources': ('main_panel',),
    'asset_classes': 'all',
    'excluded_products': ('L_F', 'PP_F', 'V_F'),
    'universe': 'use_presets',

    # ---- 因子与对照 ----
    'factor_parameter_space': {},
    'fixed_parameters': {},
    'reference_variant': {},
    'controls': {},
    'control_blocks': [('无', ())],
    'complementarity_targets': (),

    # ---- 预测评估 ----
    'horizons': [1, 5, 10, 15, 20, 30, 60],
    'primary_horizon': 5,
    'decay_max_horizon': 60,
    'decay_report_horizons': [1, 2, 3, 5, 7, 10, 15, 20, 30, 40, 60],
    'clip': 3.0,
    'min_obs': 5,
    'annualization_factor': 252,
    'inference': {
        'nw_max_lags': 4,
        'bs_block_size': None,
        'bs_seed': 42,
        'bs_reps': 500,
        'bs_confidence_level': 0.95,
    },

    # ---- 组合实验 ----
    'min_products': 10,
    'max_product_weight': 0.2,
    'risk': {
        'volatility_lookback': 60,
        'volatility_min_periods': 30,
        'covariance_lookback': 120,
        'covariance_min_periods': 60,
        'target_volatility': 0.1,
    },
    'max_gross': 2.5,
    'max_volatility_scaler': 2.5,
    'cost_rate': 0.0003,
    'cost_stress_bps': [1, 3, 5, 8],
    'missing_return_policy': 'default_to_zero_and_warning',
    'performance_periods': [(2005, 2009), (2010, 2014), (2015, 2019), (2020, 2024)],

    # ---- 稳健性 ----
    'anchor_n_anchors': 5,
    'scan_n_anchors': 10,
    'scan_n_jobs': 6,
    'scan_batch_size': 2,
    'complementarity': {
        'rolling_window': 252,
        'rolling_min_periods': 20,
    },

    # ---- Walk-forward ----
    'walk_forward': {
        'train_years': 3,
        'validation_years': 0,
        'test_years': 1,
        'mode': 'rolling',
        'embargo': 5,
        'selection_n_anchors': 5,
        'lookback_interval_ratio': 1.0,
        'selection_rules': ('A', 'C'),
        'lookback_parameter': None,
    },

    # ---- 归因与呈现 ----
    'attribution': {'top_n_years': 3, 'top_n_products': 5},
    'presentation': {'figure_dpi': 75, 'attribution_dpi': 95},
}

#: 跨 notebook 冻结的对照因子参数（与模板 SignedOpenInterestChange 一致）。
CONTROL_ROLL: dict[str, Any] = {
    'combination': 'near_dominant',
    'near_dte_min': 14,
    'far_dte_max': 365,
    'price_col': 'Close',
    'volnorm': False,
}
CONTROL_MOMENTUM: dict[str, Any] = {
    'lookback': 15,
    'volnorm': True,
    'vol_lookback': 60,
    'vol_min_periods': 30,
}
#: 仓单流量对照，取 RECEIPT-v2 的参考变体口径（库默认 20/5）。
CONTROL_RECEIPT: dict[str, Any] = {
    'lookback': 20,
    'ffill_limit': 5,
}


def _protocol(**overrides: Any) -> dict[str, Any]:
    """在公共协议上做浅层覆盖（嵌套字典整体替换，避免意外继承）。"""
    protocol = dict(COMMON_PROTOCOL)
    protocol.update(overrides)
    return protocol


BOUNDARY = (
    '**边界**：本 notebook 不建模真实成交、涨跌停无法成交、容量冲击、精确手续费、'
    '整数手数和保证金；成本是单一费率的线性换手代理，换月成本未单独计入。'
    '所有结论仅适用于本文件冻结的数据、信号、约束和开发期历史。'
)

# ============================================================
# 1. MomentumFactor
# ============================================================

MOMENTUM = {
    'name': 'momentum_factor',
    'kind': 'momentum',
    'protocol_id': 'MOM-v2',
    'title': '`MomentumFactor`（动量）单因子研究',
    'display_name': 'MomentumFactor（动量）',
    'class_module': 'factors.library.basic',
    'class_name': 'MomentumFactor',
    'problem_md': [
        '**经济假设**：信息扩散缓慢、资金流具有持续性，过去一段时间的累计收益'
        '会延续到未来；按波动率归一后，信号在不同品种之间更可比。',
        '',
        '**统计假设**：过去收益对未来收益存在稳定的正向预测关系；在控制展期收益率'
        '（`roll_yield_near_dominant`，DTE 14–365，原值）后仍有增量。本因子的'
        '唯一参照因子是展期收益率，不做与动量的自我对照。',
        '',
        '**投资假设**：把同一信号分别映射为截面排名多空（CS）与时序逆波动率 + '
        '目标波动率（TS）两种研究组合后，扣除代理成本仍能获得可解释的收益。',
        '',
        BOUNDARY,
    ],
    'section3_md': [
        '本节回答三个问题：',
        '',
        '1. 12 个变体（6 个形成窗口 × 原值/波动率归一）的覆盖、截面均值/离散度和'
        '极端值是否可比；',
        '2. 参考变体（`lookback=15, volnorm=True`，波动率窗口 60/30）的分布是否被'
        '少数极端收益主导；',
        '3. 因子与标签的联合覆盖是否足够。',
        '',
        '表 3.1 用完整数据窗口做数据质量审计；从表 3.2 起，所有预测与组合结论统一'
        '使用研究期。`clip=3.0` 只作用于预测评估与时序组合信号；截面排名多空（CS）'
        '对单调截断不变，因此 CS 的 `clip_bound` 保持 `None`。参考变体是波动率归一'
        '信号，量级接近 N(0,1)，截断只在尾部起作用；原值变体量级更小，截断基本不触发。',
    ],
    'section42_md': [
        '两种模型：',
        '',
        '1. **无控制**：`label ~ factor`，作为基准；',
        '2. **+展期**：`label ~ factor + roll_yield_near_dominant`。',
        '',
        'CS 使用逐日截面回归系数的均值检验（Newey-West）；TS 同时给出分品种系数分布、'
        'pooled product-FE 和 pooled product×time-FE。product-FE 控制“品种长期差异”，'
        'product×time-FE 控制“每一天的市场共同冲击”。本因子的参照因子只有展期，'
        '按协议不加入动量自身。',
    ],
    'section6_md': [
        '四种相关性，从“信号长得像不像”逐步走到“组合收益是否互补”：',
        '',
        '| 指标 | 回答的问题 | 口径 |',
        '|---|---|---|',
        '| `signal_rank_corr` | 两个因子给品种的排序像不像？ | 逐日截面 Spearman 相关的均值 |',
        '| `ic_series_corr` | 两个因子的预测能力是否同高同低？ | CS：逐日 IC 序列相关；TS：分品种 IC 相关 |',
        '| `mean_position_corr` | 两个策略的持仓像不像？ | 同一 spec 下目标权重的逐日截面相关均值 |',
        '| `return_corr` | 两个策略的净收益是否同涨同跌？ | 逐日 `proxy_net_return` 相关 |',
        '| `both_negative_fraction` | 两个策略是否经常同时亏损？ | 共同亏损日占比；与独立性基准对比 |',
        '',
        '本因子的唯一对照是展期收益率。低相关不等于有增益：一个有效因子配一个纯噪声，'
        '`return_corr` 可能很低，但合成后只会拖累。',
    ],
    'section72_md': [
        '- 训练期 3 年滚动，测试期下一年，`embargo=5`，避免标签跨期泄漏。',
        '- 候选 = 12 个因子变体 × 7 个持有期 = 84 个。',
        '- 三套选参规则：',
        '  - **A**：只看训练期第 0 个 anchor 的 Sharpe（旧规则，基准）；',
        '  - **C**：取训练期 5 个均匀 anchor 的平均 Sharpe，降低单相位 timing luck；',
        '  - **B**：在 C 的基础上，只允许 `lookback >= lookback_interval_ratio × horizon`，'
        '默认 ratio=1。',
        '- 平手规则：先比平均 Sharpe，再比 anchor 间标准差（越小越稳），最后比候选编号。',
        '- 测试：用选中的参数在下一年重新跑一次组合，取目标权重；把各测试年分别拼成'
        'A/C/B 三条连续样本外权重，再统一计算成本和绩效。',
        '',
        '这里不预写“C 一定优于 A”或“B 一定优于 C”。如果 C 没有改善，说明单 anchor '
        '不是主要问题；如果 B 没有改善，说明时间尺度先验没有得到样本外支持。',
    ],
    'protocol': _protocol(
        data_sources=('main_panel', 'term_structure'),
        asset_classes='all',
        factor_parameter_space={
            'lookback': [5, 10, 15, 20, 30, 60],
            'volnorm': [True, False],
        },
        fixed_parameters={
            'vol_method': 'std', 'vol_lookback': 60, 'vol_min_periods': 30,
        },
        reference_variant={'lookback': 15, 'volnorm': True},
        controls={'roll': CONTROL_ROLL},
        control_blocks=[('无', ()), ('+展期', ('roll',))],
        complementarity_targets=('roll',),
        walk_forward={
            'train_years': 3, 'validation_years': 0, 'test_years': 1,
            'mode': 'rolling', 'embargo': 5,
            'selection_n_anchors': 5,
            'lookback_interval_ratio': 1.0,
            'selection_rules': ('A', 'C', 'B'),
            'lookback_parameter': 'lookback',
        },
        scan_presentation={
            'facet_rows': ['volnorm'], 'facet_cols': [], 'x': 'lookback',
            'row_order': [True, False],
            'x_order': [5, 10, 15, 20, 30, 60],
            'figsize': [12.0, 5.6],
        },
    ),
}

# ============================================================
# 2. RollYieldFactor
# ============================================================

ROLL_YIELD = {
    'name': 'roll_yield_factor',
    'kind': 'roll_yield',
    'protocol_id': 'ROLL-v2',
    'title': '`RollYieldFactor`（展期收益率）单因子研究',
    'display_name': 'RollYieldFactor（展期收益率）',
    'class_module': 'factors.library.basic',
    'class_name': 'RollYieldFactor',
    'problem_md': [
        '**经济假设**：期限结构斜率刻画“持有现货相对展期”的成本；backwardation '
        '越强，多头获得的展期收益越高，因此斜率是 carry 的直接代理。',
        '',
        '**统计假设**：展期收益率对未来收益存在稳定的正向预测关系。按本次研究协议，'
        '本因子**不设任何参照因子**：回归中不加入控制变量，也不检验它与其他因子的'
        '互补性。原因是展期收益率本身是期限结构类因子的基准，先把它单独定准，'
        '再让它作为其他因子的对照。',
        '',
        '**投资假设**：把同一信号分别映射为截面排名多空（CS）与时序逆波动率 + '
        '目标波动率（TS）两种研究组合后，扣除代理成本仍能获得可解释的收益。',
        '',
        BOUNDARY,
    ],
    'section3_md': [
        '本节回答三个问题：',
        '',
        '1. 32 个变体（4 种合约配对 × 2 个近月 DTE 下限 × 2 个远月 DTE 上限 × '
        '原值/波动率归一）的覆盖、截面均值/离散度和极端值是否可比；',
        '2. 参考变体（`near_dominant`，DTE 14–365，原值）的分布是否被少数极端斜率'
        '主导；',
        '3. 因子与标签的联合覆盖是否足够，哪些品种的系统性缺失需要解释。',
        '',
        '注意：`RollYieldFactor.name` 不含 DTE 参数，同一 combination 下不同 DTE 的'
        '变体会重名，因此本 notebook 用自建的唯一变体键（`combination|dte|raw/norm`）'
        '标识所有中间结果。波动率窗口固定为 60/30，只作为 `volnorm=True` 变体的尺度'
        '参数，不单独扫描。',
    ],
    'section42_md': [
        '按协议，本因子不设参照因子，因此只报告一个模型：',
        '',
        '1. **无控制**：`label ~ factor`，作为基准；',
        '',
        'CS 使用逐日截面回归系数的均值检验（Newey-West）；TS 同时给出分品种系数分布、'
        'pooled product-FE 和 pooled product×time-FE。因为没有任何控制变量，这张表'
        '回答的是“展期收益率单独看有多强”，而不是“控制别的因子后还有没有增量”。',
    ],
    'section6_md': [
        '按本次研究协议，展期收益率**不设参照因子**：',
        '',
        '- 回归中不加入控制变量（见 4.2，只有“无控制”一个模型）；',
        '- 不检验它与任何其他因子的互补性，因此本节没有分析内容。',
        '',
        '这一节保留标题，是为了让四份单因子 notebook 的章节编号和表号可以互相对照；'
        '它在展期因子的研究里是“不适用”，不是遗漏。',
    ],
    'section72_md': [
        '- 训练期 3 年滚动，测试期下一年，`embargo=5`，避免标签跨期泄漏。',
        '- 候选 = 32 个因子变体 × 7 个持有期 = 224 个。',
        '- 两套选参规则：',
        '  - **A**：只看训练期第 0 个 anchor 的 Sharpe（旧规则，基准）；',
        '  - **C**：取训练期 5 个均匀 anchor 的平均 Sharpe，降低单相位 timing luck。',
        '- 本因子没有形成窗口（`lookback`）参数，因此**不启用规则 B**（时间尺度先验'
        '没有对应的参数轴）；这是协议层面的决定，不是候选集为空。',
        '- 平手规则：先比平均 Sharpe，再比 anchor 间标准差（越小越稳），最后比候选编号。',
        '- 测试：用选中的参数在下一年重新跑一次组合，取目标权重；把各测试年分别拼成'
        'A/C 两条连续样本外权重，再统一计算成本和绩效。',
    ],
    'protocol': _protocol(
        data_sources=('main_panel', 'term_structure'),
        asset_classes='all',
        factor_parameter_space={
            'combination': [
                'near_next', 'near_dominant', 'near_farthest', 'dominant_secondary',
            ],
            'near_dte_min': [0, 14],
            'far_dte_max': [180, 365],
            'volnorm': [False, True],
        },
        fixed_parameters={
            'price_col': 'Close', 'vol_method': 'std',
            'vol_lookback': 60, 'vol_min_periods': 30,
        },
        reference_variant={
            'combination': 'near_dominant', 'near_dte_min': 14,
            'far_dte_max': 365, 'volnorm': False,
        },
        controls={},
        control_blocks=[('无', ())],
        complementarity_targets=(),
        walk_forward={
            'train_years': 3, 'validation_years': 0, 'test_years': 1,
            'mode': 'rolling', 'embargo': 5,
            'selection_n_anchors': 5,
            'lookback_interval_ratio': 1.0,
            'selection_rules': ('A', 'C'),
            'lookback_parameter': None,
        },
        scan_presentation={
            'facet_rows': ['combination'], 'facet_cols': ['volnorm'],
            'x': 'dte_band',
            'row_order': [
                'near_next', 'near_dominant', 'near_farthest', 'dominant_secondary',
            ],
            'col_order': [False, True],
            'x_order': ['0-180', '0-365', '14-180', '14-365'],
            'figsize': [14.0, 15.0],
        },
    ),
}

# ============================================================
# 3. CurveSlope
# ============================================================

CURVE_SLOPE = {
    'name': 'curve_slope',
    'kind': 'curve_slope',
    'protocol_id': 'SLOPE-v2',
    'title': '`CurveSlope`（全曲线斜率）单因子研究',
    'display_name': 'CurveSlope（全曲线斜率）',
    'class_module': 'factors.library.basic',
    'class_name': 'CurveSlope',
    'problem_md': [
        '**经济假设**：只用近月与远月两个点估计斜率会受合约选择影响；用全部活跃合约'
        '做加权回归，能更稳健地刻画整条期限结构的 backwardation/contango。',
        '',
        '**统计假设**：全曲线斜率对未来收益存在稳定的正向预测关系；在控制展期收益率'
        '与动量后仍有增量。参照因子为展期收益率与动量。',
        '',
        '**投资假设**：把同一信号分别映射为截面排名多空（CS）与时序逆波动率 + '
        '目标波动率（TS）两种研究组合后，扣除代理成本仍能获得可解释的收益。',
        '',
        '**样本边界**：期限结构类因子只对商品有意义，因此本 notebook 显式剔除'
        '`financial`（股指/国债）品种；这是协议口径，不在分析 cell 里暗改。'
        '`CurveSlope` 要求每个截面至少 3 个有效合约，覆盖率会明显低于只使用'
        '主力/次主力的展期因子。',
        '',
        BOUNDARY,
    ],
    'section3_md': [
        '本节回答三个问题：',
        '',
        '1. 6 个变体（2 种回归权重 × 3 个 DTE 区间）的覆盖、截面均值/离散度和极端值'
        '是否可比；',
        '2. 参考变体（`OpenInterest` 加权，DTE 3–300，`min_volume=100`，'
        '`min_contract_fit=3`）的分布形态；',
        '3. 因子与标签的联合覆盖是否足够。',
        '',
        '`CurveSlope` 单次计算较慢（约 1–2 分钟），因此协议只覆盖 `weight_var` 与'
        'DTE 区间两个机制轴，价格口径固定 `Close`、流动性门槛固定 100 手、最少'
        '合约数固定 3。跨 DTE 区间比较时，必须同时读覆盖率，避免把截面收缩误读为'
        '期限结构效应。',
    ],
    'section42_md': [
        '三种模型：',
        '',
        '1. **无控制**：`label ~ factor`，作为基准；',
        '2. **+展期**：`label ~ factor + roll_yield_near_dominant`；',
        '3. **+展期+动量**：`label ~ factor + roll_yield_near_dominant + momentum_15_volnorm`。',
        '',
        'CS 使用逐日截面回归系数的均值检验（Newey-West）；TS 同时给出分品种系数分布、'
        'pooled product-FE 和 pooled product×time-FE。两个控制变量与模板及另外三份'
        'notebook 完全一致。',
    ],
    'section6_md': [
        '四种相关性，从“信号长得像不像”逐步走到“组合收益是否互补”：',
        '',
        '| 指标 | 回答的问题 | 口径 |',
        '|---|---|---|',
        '| `signal_rank_corr` | 两个因子给品种的排序像不像？ | 逐日截面 Spearman 相关的均值 |',
        '| `ic_series_corr` | 两个因子的预测能力是否同高同低？ | CS：逐日 IC 序列相关；TS：分品种 IC 相关 |',
        '| `mean_position_corr` | 两个策略的持仓像不像？ | 同一 spec 下目标权重的逐日截面相关均值 |',
        '| `return_corr` | 两个策略的净收益是否同涨同跌？ | 逐日 `proxy_net_return` 相关 |',
        '| `both_negative_fraction` | 两个策略是否经常同时亏损？ | 共同亏损日占比；与独立性基准对比 |',
        '',
        '本因子的参照因子是展期收益率与动量。低相关不等于有增益：一个有效因子配一个'
        '纯噪声，`return_corr` 可能很低，但合成后只会拖累。',
    ],
    'section72_md': [
        '- 训练期 3 年滚动，测试期下一年，`embargo=5`，避免标签跨期泄漏。',
        '- 候选 = 6 个因子变体 × 7 个持有期 = 42 个。',
        '- 两套选参规则：',
        '  - **A**：只看训练期第 0 个 anchor 的 Sharpe（旧规则，基准）；',
        '  - **C**：取训练期 5 个均匀 anchor 的平均 Sharpe，降低单相位 timing luck。',
        '- 本因子没有形成窗口（`lookback`）参数，因此**不启用规则 B**；这是协议层面的'
        '决定，不是候选集为空。',
        '- 平手规则：先比平均 Sharpe，再比 anchor 间标准差（越小越稳），最后比候选编号。',
        '- 测试：用选中的参数在下一年重新跑一次组合，取目标权重；把各测试年分别拼成'
        'A/C 两条连续样本外权重，再统一计算成本和绩效。',
    ],
    'protocol': _protocol(
        data_sources=('main_panel', 'term_structure'),
        asset_classes=(
            'agricultural', 'energy_chemical',
            'ferrous_metal', 'nonferrous_metal',
        ),
        factor_parameter_space={
            'weight_var': ['OpenInterest', 'Volume'],
            'dte': [(3, 180), (3, 300), (14, 300)],
        },
        fixed_parameters={
            'price_col': 'Close', 'min_volume': 100, 'min_contract_fit': 3,
        },
        reference_variant={
            'weight_var': 'OpenInterest', 'dte': (3, 300),
        },
        controls={'roll': CONTROL_ROLL, 'momentum': CONTROL_MOMENTUM},
        control_blocks=[
            ('无', ()), ('+展期', ('roll',)), ('+展期+动量', ('roll', 'momentum')),
        ],
        complementarity_targets=('roll', 'momentum'),
        walk_forward={
            'train_years': 3, 'validation_years': 0, 'test_years': 1,
            'mode': 'rolling', 'embargo': 5,
            'selection_n_anchors': 5,
            'lookback_interval_ratio': 1.0,
            'selection_rules': ('A', 'C'),
            'lookback_parameter': None,
        },
        scan_presentation={
            'facet_rows': ['weight_var'], 'facet_cols': [], 'x': 'dte_band',
            'row_order': ['OpenInterest', 'Volume'],
            'x_order': ['3-180', '3-300', '14-300'],
            'figsize': [12.0, 5.6],
        },
    ),
}

# ============================================================
# 4. ReceiptChange
# ============================================================

RECEIPT_CHANGE = {
    'name': 'receipt_change',
    'kind': 'receipt_change',
    'protocol_id': 'RECEIPT-v2',
    'title': '`ReceiptChange`（仓单变化）单因子研究',
    'display_name': 'ReceiptChange（仓单变化）',
    'class_module': 'factors.library.others.future_native.delivery',
    'class_name': 'ReceiptChange',
    'problem_md': [
        '**经济假设**：注册仓单是“已注册、可交割”的供给凭证。仓单增加意味着可交割'
        '现货流入交割库，供给相对宽松；仓单注销/流出意味着供给趋紧。因子取仓单量'
        '对数变化的相反数（`-[log(1+W_t) - log(1+W_{t-lookback})]`），仓单下降偏多。',
        '',
        '**统计假设**：仓单流量对未来收益存在稳定的预测关系；在控制展期收益率与动量后'
        '仍有增量。参照因子为展期收益率与动量。',
        '',
        '**投资假设**：把同一信号分别映射为截面排名多空（CS）与时序逆波动率 + '
        '目标波动率（TS）两种研究组合后，扣除代理成本仍能获得可解释的收益。',
        '',
        '**样本边界**：CZCE 仓单自 2018-01-02 起才可获取，研究期因此固定为 '
        '2018-01-02 至 2024-12-31；数据窗口向前留出 2017 年只用于控制变量与波动率'
        '预热。样本只有 7 年，walk-forward 只有 4 个测试年（2021–2024），结论强度'
        '天然弱于另外三份 notebook。仓单不是社会总库存，只解释交割月附近的供给约束；'
        '期限结构与仓单因子只对商品有意义，因此显式剔除 `financial`。',
        '',
        BOUNDARY,
    ],
    'section3_md': [
        '本节回答三个问题：',
        '',
        '1. 10 个变体（5 个回看窗口 × 2 个填充上限）的覆盖、截面均值/离散度和极端值'
        '是否可比；',
        '2. 参考变体（`lookback=20, ffill_limit=5`，库默认口径）的分布形态；',
        '3. 因子与标签的联合覆盖是否足够，哪些交易所/品种的系统性缺失需要解释。',
        '',
        '仓单是稀疏发布的数据：`ffill_limit=0` 只在真实发布日有值，`ffill_limit=5` '
        '最多把最近一次观测向前填充 5 个交易日。参考变体取库默认的 20/5，而不是旧 '
        'notebook 的样本内最优，避免把上一轮的选择带进新协议。',
    ],
    'section42_md': [
        '三种模型：',
        '',
        '1. **无控制**：`label ~ factor`，作为基准；',
        '2. **+展期**：`label ~ factor + roll_yield_near_dominant`；',
        '3. **+展期+动量**：`label ~ factor + roll_yield_near_dominant + momentum_15_volnorm`。',
        '',
        'CS 使用逐日截面回归系数的均值检验（Newey-West）；TS 同时给出分品种系数分布、'
        'pooled product-FE 和 pooled product×time-FE。控制变量在 2017 年预热，'
        '研究期起点（2018-01-02）上应已可用；若某控制列大面积为空，说明预热不足，'
        '应在数据边界里如实记录。',
    ],
    'section6_md': [
        '四种相关性，从“信号长得像不像”逐步走到“组合收益是否互补”：',
        '',
        '| 指标 | 回答的问题 | 口径 |',
        '|---|---|---|',
        '| `signal_rank_corr` | 两个因子给品种的排序像不像？ | 逐日截面 Spearman 相关的均值 |',
        '| `ic_series_corr` | 两个因子的预测能力是否同高同低？ | CS：逐日 IC 序列相关；TS：分品种 IC 相关 |',
        '| `mean_position_corr` | 两个策略的持仓像不像？ | 同一 spec 下目标权重的逐日截面相关均值 |',
        '| `return_corr` | 两个策略的净收益是否同涨同跌？ | 逐日 `proxy_net_return` 相关 |',
        '| `both_negative_fraction` | 两个策略是否经常同时亏损？ | 共同亏损日占比；与独立性基准对比 |',
        '',
        '本因子的参照因子是展期收益率与动量。注意：受仓单覆盖率限制，某些品种在'
        '对照信号上可能没有值，配对样本会小于全样本；`n_obs` 列应结合覆盖率阅读。',
    ],
    'section72_md': [
        '- 训练期 3 年滚动，测试期下一年，`embargo=5`，避免标签跨期泄漏。',
        '- 候选 = 10 个因子变体 × 7 个持有期 = 70 个。',
        '- 三套选参规则：',
        '  - **A**：只看训练期第 0 个 anchor 的 Sharpe（旧规则，基准）；',
        '  - **C**：取训练期 5 个均匀 anchor 的平均 Sharpe；',
        '  - **B**：在 C 的基础上，只允许 `lookback >= lookback_interval_ratio × horizon`。',
        '- 只有 4 个测试年（2021–2024），每折的训练窗口只有 3 年；样本外结论的统计'
        '精度有限，不能与 2005 起的另外三份 notebook 直接比强弱。',
        '- 测试：用选中的参数在下一年重新跑一次组合，取目标权重；把各测试年分别拼成'
        'A/C/B 三条连续样本外权重，再统一计算成本和绩效。',
    ],
    'protocol': _protocol(
        start_date='2017-01-01',
        research_start='2018-01-02',
        first_test_year=2021,
        data_sources=('main_panel', 'term_structure', 'warehouse_receipt'),
        receipt_data_guard={
            'warehouse_receipt_dir': 'db/fundamental/warehouse_receipts',
            'drop_products_without_file': True,
        },
        asset_classes=(
            'agricultural', 'energy_chemical',
            'ferrous_metal', 'nonferrous_metal',
        ),
        factor_parameter_space={
            'lookback': [5, 10, 20, 40, 60],
            'ffill_limit': [0, 5],
        },
        fixed_parameters={},
        reference_variant={'lookback': 20, 'ffill_limit': 5},
        controls={'roll': CONTROL_ROLL, 'momentum': CONTROL_MOMENTUM},
        control_blocks=[
            ('无', ()), ('+展期', ('roll',)), ('+展期+动量', ('roll', 'momentum')),
        ],
        complementarity_targets=('roll', 'momentum'),
        performance_periods=[(2018, 2020), (2021, 2022), (2023, 2024)],
        walk_forward={
            'train_years': 3, 'validation_years': 0, 'test_years': 1,
            'mode': 'rolling', 'embargo': 5,
            'selection_n_anchors': 5,
            'lookback_interval_ratio': 1.0,
            'selection_rules': ('A', 'C', 'B'),
            'lookback_parameter': 'lookback',
        },
        scan_presentation={
            'facet_rows': ['ffill_limit'], 'facet_cols': [], 'x': 'lookback',
            'row_order': [0, 5],
            'x_order': [5, 10, 20, 40, 60],
            'figsize': [12.0, 6.4],
        },
    ),
}

# ============================================================
# 5. OpenInterestExhaustion
# ============================================================

OI_EXHAUSTION = {
    'name': 'open_interest_exhaustion',
    'kind': 'oi_exhaustion',
    'protocol_id': 'OIE-v2',
    'title': '`OpenInterestExhaustion`（减仓衰竭）单因子研究',
    'display_name': 'OpenInterestExhaustion（减仓衰竭）',
    'class_module': 'factors.library.others.future_native.open_interest',
    'class_name': 'OpenInterestExhaustion',
    'problem_md': [
        '**经济假设**：持仓量下降意味着已有头寸在离场，而不是新资金进入。结合价格'
        '方向可以区分两种“衰竭”：价格下跌且持仓减少，更像多头止损/被动退出，抛压'
        '可能衰竭，偏反转向上；价格上涨且持仓减少，更像空头回补，上涨缺乏新多承接，'
        '偏反转向下。因此因子取“价格方向 × 减仓幅度”的相反数。',
        '',
        '**统计假设**：减仓衰竭信号对未来收益存在稳定的预测关系（方向偏反转）；在'
        '控制展期收益率与动量后仍有增量。参照因子为展期收益率与动量。',
        '',
        '**投资假设**：把同一信号分别映射为截面排名多空（CS）与时序逆波动率 + '
        '目标波动率（TS）两种研究组合后，扣除代理成本仍能获得可解释的收益。',
        '',
        '**样本边界**：本因子只依赖主面板的收益率、持仓量与主力合约，因此按协议保留'
        '全部资产类别（含 `financial`），与 `SignedOpenInterestChange` 模板口径一致；'
        '主力合约在回看窗口内切换时因子返回 NaN，避免持仓量因换月机械跳变。',
        '',
        BOUNDARY,
    ],
    'section3_md': [
        '本节回答三个问题：',
        '',
        '1. 6 个变体（`lookback ∈ {5, 10, 15, 20, 30, 60}`）的覆盖、截面均值/离散度'
        '和极端值是否可比；',
        '2. 参考变体（`lookback=5`，库默认口径）的分布是否被少数极端减仓观测主导；',
        '3. 因子与标签的联合覆盖是否足够。',
        '',
        '参考变体取库默认的 5 日，而不是模板里 `SignedOpenInterestChange` 的 15 日：'
        '减仓衰竭是短周期的资金流信号，5 日窗口与库默认值一致，也避免把另一因子'
        '的选择带进本协议。`clip=3.0` 只作用于预测评估与时序组合信号；CS 对单调'
        '截断不变，因此保持 `None`。因子在“价格与持仓同向增加”的象限取 0（不是缺失），'
        '因此分布会在 0 处有明显的质量点。',
    ],
    'section42_md': [
        '三种模型：',
        '',
        '1. **无控制**：`label ~ factor`，作为基准；',
        '2. **+展期**：`label ~ factor + roll_yield_near_dominant`；',
        '3. **+展期+动量**：`label ~ factor + roll_yield_near_dominant + momentum_15_volnorm`。',
        '',
        'CS 使用逐日截面回归系数的均值检验（Newey-West）；TS 同时给出分品种系数分布、'
        'pooled product-FE 和 pooled product×time-FE。两个控制变量与模板及另外三份'
        'notebook 完全一致。',
    ],
    'section6_md': [
        '四种相关性，从“信号长得像不像”逐步走到“组合收益是否互补”：',
        '',
        '| 指标 | 回答的问题 | 口径 |',
        '|---|---|---|',
        '| `signal_rank_corr` | 两个因子给品种的排序像不像？ | 逐日截面 Spearman 相关的均值 |',
        '| `ic_series_corr` | 两个因子的预测能力是否同高同低？ | CS：逐日 IC 序列相关；TS：分品种 IC 相关 |',
        '| `mean_position_corr` | 两个策略的持仓像不像？ | 同一 spec 下目标权重的逐日截面相关均值 |',
        '| `return_corr` | 两个策略的净收益是否同涨同跌？ | 逐日 `proxy_net_return` 相关 |',
        '| `both_negative_fraction` | 两个策略是否经常同时亏损？ | 共同亏损日占比；与独立性基准对比 |',
        '',
        '本因子的参照因子是展期收益率与动量。减仓衰竭与有符号增仓共享同一套计算框架，'
        '但取的是相反象限；它与动量的相关尤其值得看，因为两者都可能被短期反转驱动。',
    ],
    'section72_md': [
        '- 训练期 3 年滚动，测试期下一年，`embargo=5`，避免标签跨期泄漏。',
        '- 候选 = 6 个因子变体 × 7 个持有期 = 42 个。',
        '- 三套选参规则：',
        '  - **A**：只看训练期第 0 个 anchor 的 Sharpe（旧规则，基准）；',
        '  - **C**：取训练期 5 个均匀 anchor 的平均 Sharpe；',
        '  - **B**：在 C 的基础上，只允许 `lookback >= lookback_interval_ratio × horizon`。',
        '- 平手规则：先比平均 Sharpe，再比 anchor 间标准差（越小越稳），最后比候选编号。',
        '- 测试：用选中的参数在下一年重新跑一次组合，取目标权重；把各测试年分别拼成'
        'A/C/B 三条连续样本外权重，再统一计算成本和绩效。',
        '',
        '这里不预写“C 一定优于 A”或“B 一定优于 C”；三套规则的结果只作为选择噪声与'
        '时间尺度先验的对照。',
    ],
    'protocol': _protocol(
        data_sources=('main_panel', 'term_structure'),
        asset_classes='all',
        factor_parameter_space={
            'lookback': [5, 10, 15, 20, 30, 60],
        },
        fixed_parameters={},
        reference_variant={'lookback': 5},
        controls={'roll': CONTROL_ROLL, 'momentum': CONTROL_MOMENTUM},
        control_blocks=[
            ('无', ()), ('+展期', ('roll',)), ('+展期+动量', ('roll', 'momentum')),
        ],
        complementarity_targets=('roll', 'momentum'),
        walk_forward={
            'train_years': 3, 'validation_years': 0, 'test_years': 1,
            'mode': 'rolling', 'embargo': 5,
            'selection_n_anchors': 5,
            'lookback_interval_ratio': 1.0,
            'selection_rules': ('A', 'C', 'B'),
            'lookback_parameter': 'lookback',
        },
        scan_presentation={
            'facet_rows': [], 'facet_cols': [], 'x': 'lookback',
            'row_order': [], 'col_order': [],
            'x_order': [5, 10, 15, 20, 30, 60],
            'figsize': [10.0, 4.6],
        },
    ),
}

# ============================================================
# 6. SeasonalReceiptScarcity
# ============================================================

SEASONAL_RECEIPT_SCARCITY = {
    'name': 'seasonal_receipt_scarcity',
    'kind': 'seasonal_receipt',
    'protocol_id': 'SRS-v1',
    'title': '`SeasonalReceiptScarcity`（季节仓单稀缺）单因子研究',
    'display_name': 'SeasonalReceiptScarcity（季节仓单稀缺）',
    'class_module': 'factors.library.others.future_native.delivery',
    'class_name': 'SeasonalReceiptScarcity',
    'problem_md': [
        '**经济假设**：注册仓单是「已注册、可交割」的供给凭证，且其水平有强季节性'
        '（农产品收割季累库、工业品春节前后累库）。把当前仓单与「历史同季节」的分布'
        '比较，比直接看环比变化更接近真实的供给松紧：当前仓单低于历史同周常态时，'
        '可交割供给偏紧，近月价格更容易获得支撑。因子取'
        '`F_t = -(x_t - mean(H_t)) / std(H_t)`，其中 `x_t = log(1+W_t)`，'
        '`H_t` 是 `t-365` 天之前、同 ISO 周（±`week_window`）的历史样本。',
        '',
        '**统计假设**：季节稀缺度对未来收益存在稳定的预测关系；在控制展期收益率、'
        '动量与同胞仓单流量因子（`ReceiptChange`，`lookback=20, ffill_limit=5`）后仍有'
        '增量。加入仓单流量对照，是为了回答「水平型季节稀缺是否只是流量变化的另一种'
        '写法」；这一选择按机制先验确定，不依据实测相关性。',
        '',
        '**投资假设**：把同一信号分别映射为截面排名多空（CS）与时序逆波动率 + '
        '目标波动率（TS）两种研究组合后，扣除代理成本仍能获得可解释的收益。',
        '',
        '**样本边界**：仓单库的起点是分层的——DCE 油脂/谷物自 2006 年、SHFE 自 '
        '2014-05、CZCE 自 2018-01，且因子要求 3 年同季节历史，因此各品种的有效起点'
        '约为数据起点 + 3 年。研究期固定为 2018-01-01 至 2024-12-31，walk-forward '
        '只有 4 个测试年（2021–2024）。2018–2020 年截面中位只有 20–23 个品种，'
        '2021 年 CZCE 品种满足历史门槛后集中进入，截面跳到 37–51 个品种，这是一次'
        '结构性变化，不能当作平稳样本解读。仓单不是社会总库存，只解释交割月附近的'
        '供给约束；期限结构与仓单因子只对商品有意义，因此显式剔除 `financial`。',
        '',
        BOUNDARY,
    ],
    'section3_md': [
        '本节回答三个问题：',
        '',
        '1. 3 个变体（`week_window ∈ {0, 1, 2}`，`min_years` 固定 3）的覆盖、'
        '截面均值/离散度和极端值是否可比；',
        '2. 参考变体（`week_window=1, min_years=3`，库默认口径）的分布形态；',
        '3. 因子与标签的联合覆盖是否足够，哪些品种因历史不足 3 年而系统性缺失。',
        '',
        '`min_years` 不进入扫描网格：实测它与基准变体的逐日截面 Spearman 相关为 '
        '1.000，把它放进网格只会让候选集翻倍而几乎不产生新信息；`week_window` 才是'
        '真正的「季节带宽」机制轴。因子是逐品种历史 z-score，一阶自相关中位数约 '
        '0.95，`clip=3.0` 只在尾部起作用；CS 对单调截断不变，因此保持 `None`。'
        '同季节历史样本只有一种取值时（例如仓单连续数年恒定），样本标准差只剩浮点'
        '噪声，因子返回 NaN 而不是把噪声放大成 1e13 量级的伪极端值；这会让个别品种'
        '在样本前段缺少因子值，属于预期行为。'
        '2023 年后上市的新品种（SI、LC、AO、BR、SH、PX 等）在样本内不足 3 年，'
        '因子全为 NaN，同样属于预期行为。',
    ],
    'section42_md': [
        '四种模型：',
        '',
        '1. **无控制**：`label ~ factor`，作为基准；',
        '2. **+展期**：`label ~ factor + roll_yield_near_dominant`；',
        '3. **+展期+动量**：`label ~ factor + roll_yield_near_dominant + momentum_15_volnorm`；',
        '4. **+展期+动量+仓单变化**：再控制 `ReceiptChange(lookback=20, ffill_limit=5)`。',
        '',
        'CS 使用逐日截面回归系数的均值检验（Newey-West）；TS 同时给出分品种系数分布、'
        'pooled product-FE 和 pooled product×time-FE。前三个控制块与家族其它 notebook '
        '完全一致；第四块是本因子特有的「同胞因子增量」检验，只在本文档内使用，'
        '不冻结为跨 notebook 口径。',
    ],
    'section6_md': [
        '四种相关性，从「信号长得像不像」逐步走到「组合收益是否互补」：',
        '',
        '| 指标 | 回答的问题 | 口径 |',
        '|---|---|---|',
        '| `signal_rank_corr` | 两个因子给品种的排序像不像？ | 逐日截面 Spearman 相关的均值 |',
        '| `ic_series_corr` | 两个因子的预测能力是否同高同低？ | CS：逐日 IC 序列相关；TS：分品种 IC 相关 |',
        '| `mean_position_corr` | 两个策略的持仓像不像？ | 同一 spec 下目标权重的逐日截面相关均值 |',
        '| `return_corr` | 两个策略的净收益是否同涨同跌？ | 逐日 `proxy_net_return` 相关 |',
        '| `both_negative_fraction` | 两个策略是否经常同时亏损？ | 共同亏损日占比；与独立性基准对比 |',
        '',
        '本因子的参照因子是展期收益率、动量与仓单变化。与 `ReceiptChange` 的相关尤其'
        '值得看：两者同属交割供给机制，一个刻画水平、一个刻画流量；如果相关很高，'
        '说明季节调整没有带来新信息。低相关不等于有增益：一个有效因子配一个纯噪声，'
        '`return_corr` 可能很低，但合成后只会拖累。',
    ],
    'section72_md': [
        '- 训练期 3 年滚动，测试期下一年，`embargo=20`（等于主期限），避免标签跨期泄漏。',
        '- 候选 = 3 个因子变体 × 7 个持有期 = 21 个。',
        '- 两套选参规则：',
        '  - **A**：只看训练期第 0 个 anchor 的 Sharpe（旧规则，基准）；',
        '  - **C**：取训练期 5 个均匀 anchor 的平均 Sharpe，降低单相位 timing luck。',
        '- 本因子没有形成窗口（`lookback`）参数，因此**不启用规则 B**（时间尺度先验'
        '没有对应的参数轴）；这是协议层面的决定，不是候选集为空。',
        '- 平手规则：先比平均 Sharpe，再比 anchor 间标准差（越小越稳），最后比候选编号。',
        '- 只有 4 个测试年（2021–2024），每折训练窗口只有 3 年；样本外结论的统计精度'
        '有限，不能与 2005 起的另外几份 notebook 直接比强弱。',
        '- 测试：用选中的参数在下一年重新跑一次组合，取目标权重；把各测试年分别拼成'
        'A/C 两条连续样本外权重，再统一计算成本和绩效。',
    ],
    'protocol': _protocol(
        start_date='2013-01-01',
        research_start='2018-01-01',
        first_test_year=2021,
        data_sources=('main_panel', 'term_structure', 'warehouse_receipt'),
        receipt_data_guard={
            'warehouse_receipt_dir': 'db/fundamental/warehouse_receipts',
            'drop_products_without_file': True,
        },
        asset_classes=(
            'agricultural', 'energy_chemical',
            'ferrous_metal', 'nonferrous_metal',
        ),
        factor_parameter_space={
            'week_window': [0, 1, 2],
        },
        fixed_parameters={'min_years': 3},
        reference_variant={'week_window': 1},
        controls={
            'roll': CONTROL_ROLL,
            'momentum': CONTROL_MOMENTUM,
            'receipt': CONTROL_RECEIPT,
        },
        control_blocks=[
            ('无', ()),
            ('+展期', ('roll',)),
            ('+展期+动量', ('roll', 'momentum')),
            ('+展期+动量+仓单变化', ('roll', 'momentum', 'receipt')),
        ],
        complementarity_targets=('roll', 'momentum', 'receipt'),
        primary_horizon=20,
        performance_periods=[(2018, 2020), (2021, 2022), (2023, 2024)],
        walk_forward={
            'train_years': 3, 'validation_years': 0, 'test_years': 1,
            'mode': 'rolling', 'embargo': 20,
            'selection_n_anchors': 5,
            'lookback_interval_ratio': 1.0,
            'selection_rules': ('A', 'C'),
            'lookback_parameter': None,
        },
        scan_presentation={
            'facet_rows': [], 'facet_cols': [], 'x': 'week_window',
            'row_order': [], 'col_order': [],
            'x_order': [0, 1, 2],
            'figsize': [10.0, 4.6],
        },
    ),
}

CONFIGS = {
    'momentum': MOMENTUM,
    'roll_yield': ROLL_YIELD,
    'curve_slope': CURVE_SLOPE,
    'receipt_change': RECEIPT_CHANGE,
    'oi_exhaustion': OI_EXHAUSTION,
    'seasonal_receipt_scarcity': SEASONAL_RECEIPT_SCARCITY,
}


# ============================================================
# 渲染辅助：把协议写成可读的 Python 字面量
# ============================================================

PROTOCOL_GROUPS: list[tuple[str, list[str]]] = [
    ('数据窗口与样本', [
        'version', 'protocol_id', 'start_date', 'end_date', 'research_start',
        'first_test_year', 'last_test_year', 'data_sources', 'asset_classes',
        'excluded_products', 'universe', 'receipt_data_guard',
    ]),
    ('因子与对照', [
        'factor_parameter_space', 'fixed_parameters', 'reference_variant',
        'controls', 'control_blocks', 'complementarity_targets',
    ]),
    ('预测评估', [
        'horizons', 'primary_horizon', 'decay_max_horizon',
        'decay_report_horizons', 'clip', 'min_obs', 'annualization_factor',
        'inference',
    ]),
    ('组合实验', [
        'min_products', 'max_product_weight', 'risk', 'max_gross',
        'max_volatility_scaler', 'cost_rate', 'cost_stress_bps',
        'missing_return_policy', 'performance_periods',
    ]),
    ('稳健性', [
        'anchor_n_anchors', 'scan_n_anchors', 'scan_n_jobs', 'scan_batch_size',
        'complementarity', 'scan_presentation',
    ]),
    ('Walk-forward', ['walk_forward']),
    ('归因与呈现', ['attribution', 'presentation']),
]


def protocol_source(protocol: dict[str, Any]) -> str:
    """把协议字典渲染成带分组注释的 Python 源码（不是 JSON）。"""
    lines = [
        '# 唯一研究协议。本系列单因子 notebook 共用同一套字段；本文件只对应这一份。',
        'PROTOCAL = {',
    ]
    seen: set[str] = set()
    for comment, keys in PROTOCOL_GROUPS:
        lines.append(f'    # ---- {comment} ----')
        for key in keys:
            if key not in protocol:
                continue
            text = pprint.pformat(protocol[key], width=78, sort_dicts=False)
            text = text.replace('\n', '\n    ')
            lines.append(f'    {key!r}: {text},')
            seen.add(key)
    for key, value in protocol.items():
        if key in seen:
            continue
        text = pprint.pformat(value, width=78, sort_dicts=False)
        lines.append(f'    {key!r}: {text.replace(chr(10), chr(10) + "    ")},')
    lines.append('}')
    lines.extend([
        '',
        'import hashlib, json',
        '',
        '# 协议内部一致性检查。',
        "_expected_first_test = pd.Timestamp(PROTOCAL['research_start']).year "
        "+ PROTOCAL['walk_forward']['train_years']",
        "assert _expected_first_test == PROTOCAL['first_test_year'], (",
        "    f'first_test_year 与训练期不一致：{_expected_first_test} != "
        "{PROTOCAL[\"first_test_year\"]}'",
        ')',
        "assert PROTOCAL['walk_forward']['embargo'] == PROTOCAL['primary_horizon']",
        "assert max(PROTOCAL['decay_report_horizons']) <= PROTOCAL['decay_max_horizon']",
        "assert set(PROTOCAL['walk_forward']['selection_rules']) <= {'A', 'C', 'B'}",
        "if 'B' in PROTOCAL['walk_forward']['selection_rules']:",
        "    assert PROTOCAL['walk_forward']['lookback_parameter'] is not None",
        "assert PROTOCAL['reference_variant'], '参考变体不能为空'",
        "assert set(PROTOCAL['complementarity_targets']) <= set(PROTOCAL['controls'])",
        '',
        'PROTOCOL_HASH = hashlib.sha256(',
        "    json.dumps(PROTOCAL, sort_keys=True, default=str).encode('utf-8')",
        ').hexdigest()[:12]',
        "print(f'协议 {PROTOCAL[\"protocol_id\"]} 哈希：{PROTOCOL_HASH}')",
    ])
    return '\n'.join(lines)


if __name__ == '__main__':
    for name, cfg in CONFIGS.items():
        print(f'--- {name} ({cfg["protocol_id"]}) ---')
        print(protocol_source(cfg['protocol'])[:400])
