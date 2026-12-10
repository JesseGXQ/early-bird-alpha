"""按 `protocols.py` 渲染四份协议化单因子 notebook。

用法（仓库根目录、Conda base）::

    python research/experiments/single_factor_protocol/build_notebooks.py
    python research/experiments/single_factor_protocol/build_notebooks.py --smoke

- 默认写入 ``research/notebooks/202611/<name>.ipynb``；
- ``--smoke`` 写入本目录的 ``_smoke/<name>.ipynb``，并把持有期、相位数量压到
  最小，用于在正式长跑前验证扫描 / walk-forward 代码路径。

生成后的 notebook 完全自包含：所有代码 cell 都直接写在文件里，不 import 本模块。
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import argparse
import json

import nbformat

from protocols import CONFIGS, PROTOCOL_GROUPS, protocol_source

ROOT = Path(__file__).resolve().parents[3]
TEMPLATE = ROOT / 'research/notebooks/202611/single_factor_research_standard_reorganized.ipynb'
OUTPUT_DIR = ROOT / 'research/notebooks/202611'
SMOKE_DIR = Path(__file__).resolve().parent / '_smoke'


def _md(text: str) -> str:
    return text.strip('\n') + '\n'


# ============================================================
# 各 cell 的源码
# ============================================================


def cell_title(cfg) -> str:
    p = cfg['protocol']
    return _md(f"""
# {cfg['title']}
本 notebook 是协议化单因子研究系列之一（协议 `{cfg['protocol_id']}`，冻结哈希见 §1），
沿用 `single_factor_research_standard_reorganized.ipynb` 的固定链路：

`数据审计 → 因子描述 → 预测证据（IC / 回归 / 衰减）→ 组合实验（绩效 / 换手 / 锚点 / 归因）→ 互补性 → 参数扫描 / walk-forward → 结论`

每个小节都遵循同一呈现约定：**一段说明 + 一个计算 cell + 一张主表 + 一张主图 + 一句结果解读**。
中间过程的打印、进度条和库日志全部隐藏；完整原始表只保留在附录或变量中。

## 使用方式

- 从仓库根目录、Conda `base` 环境启动 Jupyter，执行“重启内核并运行全部”。
- `PROTOCAL` 是唯一协议源，第 1 节会把它连同“人读协议卡”和摘要表一起打印出来；
  改任何字段都会改变协议哈希，旧结果不能混入。
- 数据窗口 `{p['start_date']}` 至 `{p['end_date']}`；研究期 `{p['research_start']}` 至
  `{p['end_date']}`；`{p['end_date'][:4]}` 年以后的数据属于后续多因子项目，本 notebook 不使用。
- 参考变体是 `{p['reference_variant']!r}`，它同时是别的
  notebook 引用本因子时的控制变量口径。
""")


def cell_problem(cfg) -> str:
    return _md('## 研究问题与边界\n\n' + '\n'.join(cfg['problem_md']))


def cell_section1(cfg) -> str:
    p = cfg['protocol']
    labels = {'roll': '展期（roll）', 'momentum': '动量（momentum）',
              'receipt': '仓单变化（receipt）'}
    controls = '、'.join(labels[name] for name in p['controls']) if p['controls'] else '无（按协议不设参照因子）'
    targets = '、'.join(labels[name] for name in p['complementarity_targets']) if p['complementarity_targets'] else '不适用'
    blocks = ' / '.join(label for label, _ in p['control_blocks'])
    n_variants = 1
    for values in p['factor_parameter_space'].values():
        n_variants *= len(values)
    rules = '/'.join(p['walk_forward']['selection_rules'])
    period = f"{p['performance_periods'][0][0]}–{p['performance_periods'][-1][1]}"
    card = '\n'.join([
        '| 项目 | 取值 |',
        '|---|---|',
        f"| 协议 ID | `{p['protocol_id']}`（version {p['version']}） |",
        f"| 数据窗口 | {p['start_date']} 至 {p['end_date']} |",
        f"| 研究期 | {p['research_start']} 至 {p['end_date']} |",
        f"| walk-forward 测试年 | {p['first_test_year']}–{p['last_test_year']}"
        f"（{p['last_test_year'] - p['first_test_year'] + 1} 折） |",
        f"| 数据源 | {', '.join(p['data_sources'])} |",
        f"| 资产类别 | {'全部（含 financial）' if p['asset_classes'] == 'all' else '商品（剔除 financial）'} |",
        f"| 因子变体 | {n_variants} 个：{p['factor_parameter_space']} |",
        f"| 参考变体 | `{p['reference_variant']!r}` |",
        f"| 对照因子 | {controls} |",
        f"| 回归控制块 | {blocks} |",
        f"| 互补性对照 | {targets} |",
        f"| 主期限 / 组合调仓 | {p['primary_horizon']} 个交易日 |",
        f"| 成本 | 单边 {p['cost_rate'] * 1e4:g} bp；压力档 {p['cost_stress_bps']} bp |",
        f"| Walk-forward 规则 | {rules} |",
    ])
    return _md(f"""
## 1．研究协议与可复现性

`PROTOCAL` 是唯一的研究协议，所有会影响结果的设定都写在里面，并在后文被真实引用；
`rolling_w`、`n_anchors`、`scan_n_jobs`、`first_test_year` 这类参数不再散落在分析 cell 里。

**协议卡（人读版）**

{card}

下面代码块是完整的 `PROTOCAL` 与协议一致性断言；紧随其后的表 1.1 是它的摊平版本。
改任何字段都会改变 `PROTOCOL_HASH`，旧结果不能混入。
""")


def cell_protocol_table(cfg) -> str:
    return _md(r"""
# 协议摘要表：按分组展开，嵌套字典摊平成“分组 / 参数 / 取值”。
_GROUP_SPEC = [
    ('版本与窗口', ['version', 'protocol_id', 'start_date', 'end_date', 'research_start',
                    'first_test_year', 'last_test_year']),
    ('数据与样本', ['data_sources', 'asset_classes', 'excluded_products', 'universe',
                    'receipt_data_guard']),
    ('因子与对照', ['factor_parameter_space', 'fixed_parameters', 'reference_variant',
                    'controls', 'control_blocks', 'complementarity_targets']),
    ('预测评估', ['horizons', 'primary_horizon', 'decay_max_horizon', 'decay_report_horizons',
                  'clip', 'min_obs', 'annualization_factor', 'inference']),
    ('组合实验', ['min_products', 'max_product_weight', 'risk', 'max_gross',
                  'max_volatility_scaler', 'cost_rate', 'cost_stress_bps',
                  'missing_return_policy', 'performance_periods']),
    ('稳健性', ['anchor_n_anchors', 'scan_n_anchors', 'scan_n_jobs', 'scan_batch_size',
                'complementarity', 'scan_presentation']),
    ('Walk-forward', ['walk_forward']),
    ('归因与呈现', ['attribution', 'presentation']),
]
_GROUP_OF = {
    key: group for group, keys in _GROUP_SPEC for key in keys
}
_GROUP_ORDER = [group for group, _ in _GROUP_SPEC] + ['其他']

_flat = flatten_dict(PROTOCAL)
_protocol_rows = []
for key, value in _flat:
    top = key.split('.')[0]
    if isinstance(value, (list, tuple)):
        value_text = '[' + ', '.join(str(v) for v in value) + ']'
    elif isinstance(value, dict):
        value_text = str(value)
    else:
        value_text = str(value)
    _protocol_rows.append({
        '分组': _GROUP_OF.get(top, '其他'),
        '参数': key,
        '取值': value_text,
    })
protocol_table = pd.DataFrame(_protocol_rows)
protocol_table['_order'] = protocol_table['分组'].map(
    {group: rank for rank, group in enumerate(_GROUP_ORDER)}
)
protocol_table = (
    protocol_table.sort_values(['_order'], kind='stable')
    .drop(columns='_order')
    .reset_index(drop=True)
)
show_table(protocol_table, '表 1.1  研究协议摘要', decimals=None, max_rows=80)
display(Markdown(f'协议哈希：`{PROTOCOL_HASH}`。表 1.1 与 §1 代码块是同一份协议的两种视图。'))
""")


def cell_data(cfg) -> str:
    p = cfg['protocol']
    if 'warehouse_receipt' in p['data_sources']:
        sources = """(
    'main_panel',
    'term_structure',
    DataRequirement(
        source='warehouse_receipt',
        columns=('trading_date', 'product', 'receipt_quantity'),
        request_params={'aggregate': True},
    ),
)"""
    else:
        sources = "('main_panel', 'term_structure')"
    if p['asset_classes'] == 'all':
        note = (
            '本协议保留 `financial`（股指/国债）期货；这是有意口径，不是漏配。'
        )
    else:
        note = (
            '本协议显式剔除 `financial`（股指/国债）：期限结构/仓单类因子只对商品有意义。'
            '这是协议口径，不要在其他 cell 里暗改。'
        )
    return _md(f"""
from factors import presets
from factors.models import UniverseSpec, DataRequirement

facade = presets.make_facade()
classification = facade.rule_query.classification.get_classification()

if PROTOCAL['asset_classes'] == 'all':
    required_asset_classes = sorted(classification['asset_class'].dropna().unique())
else:
    required_asset_classes = list(PROTOCAL['asset_classes'])

products_request = sorted(
    set(classification.loc[classification['asset_class'].isin(required_asset_classes), 'product'])
    - set(PROTOCAL['excluded_products'])
)

# 仓单数据守卫：缺少 parquet 文件的品种在取数时会直接报错；按协议先剔除并记录。
_dropped_no_receipt_file = []
if PROTOCAL.get('receipt_data_guard', {{}}).get('drop_products_without_file'):
    _receipt_dir = Path(PROTOCAL['receipt_data_guard']['warehouse_receipt_dir'])
    _available_receipt_products = {{
        path.stem.split('_', 1)[-1] for path in _receipt_dir.glob('*.parquet')
    }}
    _dropped_no_receipt_file = sorted(
        set(products_request) - _available_receipt_products
    )
    products_request = [
        product for product in products_request
        if product in _available_receipt_products
    ]

universe = presets.DEFAULT_UNIVERSE if PROTOCAL['universe'] == 'use_presets' \\
    else UniverseSpec(**PROTOCAL['universe'])

data_requirements = {sources}

_load_log = io.StringIO()
with redirect_stdout(_load_log), redirect_stderr(_load_log):
    dataset, facade = presets.build_dataset_with_facade(
        products=products_request,
        start_date=dt.date.fromisoformat(PROTOCAL['start_date']),
        end_date=dt.date.fromisoformat(PROTOCAL['end_date']),
        sources=data_requirements,
        universe=universe,
        exclude_products=PROTOCAL['excluded_products'],
    )

if not dataset.quality.is_valid:
    raise ValueError(f'主面板 schema 无效：{{dataset.quality.errors}}')

returned_products = sorted(dataset.main_panel.index.get_level_values('product').unique())
missing_products = sorted(set(products_request) - set(returned_products))
_asset_counts = (
    classification.loc[classification['product'].isin(returned_products)]
    .groupby('asset_class').size().rename('品种数').to_frame()
)

dataset_summary = pd.DataFrame({{
    '请求品种数': [len(products_request)],
    '返回品种数': [len(returned_products)],
    '缺失品种数': [len(missing_products)],
    '主面板行数': [len(dataset.main_panel)],
    '首个交易日': [str(dataset.main_panel.index.get_level_values('timestamp').min().date())],
    '最后交易日': [str(dataset.main_panel.index.get_level_values('timestamp').max().date())],
}}).T.rename(columns={{0: '值'}})

show_table(dataset_summary, '表 2.1  数据集摘要', decimals=None)
show_table(_asset_counts, '表 2.2  返回品种的资产类别分布', decimals=None)
display(Markdown(
    f'缺失品种：`{{missing_products}}`。主面板 schema 校验：'
    f'{{"通过" if dataset.quality.is_valid else "失败"}}。'
    '{note}'
))
if _dropped_no_receipt_file:
    display(Markdown(
        f'仓单数据守卫：因缺少 parquet 文件剔除 `{{_dropped_no_receipt_file}}`；'
        '这些品种在仓单库里没有任何记录，保留只会让取数报错。'
    ))
""")


def cell_section3(cfg) -> str:
    return _md('## 3．因子定义、变体与描述统计\n\n' + '\n'.join(cfg['section3_md']))


KEY_BODIES = {
    'momentum': (
        "return (\n"
        "        f\"lookback={params['lookback']}|\"\n"
        "        f\"{'norm' if params['volnorm'] else 'raw'}\"\n"
        "    )"
    ),
    'roll_yield': (
        "return (f\"{params['combination']}|dte{params['near_dte_min']}-\"\n"
        "            f\"{params['far_dte_max']}|{'norm' if params['volnorm'] else 'raw'}\")"
    ),
    'curve_slope': (
        "return f\"{params['weight_var']}|dte{params['dte'][0]}-{params['dte'][1]}\""
    ),
    'receipt_change': (
        "return f\"l{params['lookback']}_ff{params['ffill_limit']}\""
    ),
    'oi_exhaustion': (
        "return f\"lookback={params['lookback']}\""
    ),
    'seasonal_receipt': (
        "return f\"w{params['week_window']}_y{FIXED['min_years']}\""
    ),
}

MAKE_PARAMS_BODIES = {
    'momentum': "return {**params, **FIXED}",
    'roll_yield': "return {**params, **FIXED}",
    'receipt_change': "return {**params, **FIXED}",
    'oi_exhaustion': "return {**params, **FIXED}",
    'seasonal_receipt': "return {**params, **FIXED}",
    'curve_slope': """\
return {
        'weight_var': params['weight_var'],
        'price_col': FIXED['price_col'],
        'contract_filter_rule': {
            'min_dte': params['dte'][0],
            'max_dte': params['dte'][1],
            'min_volume': FIXED['min_volume'],
        },
        'min_contract_fit': FIXED['min_contract_fit'],
    }""",
}

COMPUTE_BODIES = {
    'momentum': "return factor.compute(dataset.main_panel)",
    'roll_yield': """\
return factor.compute(
        {
            'term_structure': dataset.auxiliary['term_structure'],
            'main_panel': dataset.main_panel,
        }
    )""",
    'curve_slope': "return factor.compute(dataset.auxiliary['term_structure'])",
    'receipt_change': """\
return factor.compute(
        {
            'main_panel': dataset.main_panel,
            'warehouse_receipt': dataset.auxiliary['warehouse_receipt'],
        }
    )""",
    'oi_exhaustion': "return factor.compute(dataset.main_panel)",
    'seasonal_receipt':
        "return factor.compute(dataset.auxiliary['warehouse_receipt']).reindex(\n"
        "        dataset.main_panel.index\n"
        "    )",
}


def cell_factor_build(cfg) -> str:
    if cfg['class_module'] == 'factors.library.basic':
        names = list(dict.fromkeys(
            ['MomentumFactor', 'RollYieldFactor', cfg['class_name']]
        ))
        basic_import = f"from factors.library.basic import {', '.join(names)}\n"
        extra_import = ''
    else:
        basic_import = "from factors.library.basic import MomentumFactor, RollYieldFactor\n"
        extra_lines = [f"from {cfg['class_module']} import {cfg['class_name']}"]
        # 仓单变化对照与季节仓单稀缺同属 delivery 模块；避免重复 import。
        if 'receipt' in cfg['protocol']['controls']:
            extra_lines.append(
                'from factors.library.others.future_native.delivery import ReceiptChange'
            )
        extra_import = '\n'.join(dict.fromkeys(extra_lines)) + '\n'
    return _md(f"""
{basic_import}{extra_import}
from factors.models import LabelSpec
from factors.labels import LabelBuilder

FACTOR_CLASS = {cfg['class_name']}
FACTOR_DISPLAY_NAME = '{cfg['display_name']}'
PARAM_AXES = list(PROTOCAL['factor_parameter_space'])
FIXED = dict(PROTOCAL['fixed_parameters'])


def variant_key(params):
    \"\"\"自建唯一变体键。

    不能用 ``Factor.name``：``RollYieldFactor.name`` 不含 DTE 参数，同一
    combination 下不同 DTE 的变体会重名。所有中间结果一律用这个键标识。
    \"\"\"
    {KEY_BODIES[cfg['kind']]}


def make_params(params):
    \"\"\"把网格参数 + 固定参数翻译成因子构造函数的关键字参数。\"\"\"
    {MAKE_PARAMS_BODIES[cfg['kind']]}


def compute_factor(factor, params):
    \"\"\"按因子声明的数据源计算因子值。\"\"\"
    {COMPUTE_BODIES[cfg['kind']]}


def build_factor_values(param_space):
    \"\"\"按参数网格计算全部变体，返回 {{变体键: 值}}、警告数与变体元数据。\"\"\"
    keys = list(param_space)
    combos = list(itertools.product(*param_space.values()))
    values, warning_counts, meta_rows = {{}}, {{}}, []
    for combo in tqdm(combos, disable=True, desc='因子变体'):
        params = dict(zip(keys, combo))
        key = variant_key(params)
        if key in values:
            continue
        factor = FACTOR_CLASS(**make_params(params))
        values[key] = compute_factor(factor, params)
        # MomentumFactor 不走 WarningMixin，没有 _warning_count；统一按 0 记。
        warning_counts[key] = int(getattr(factor, '_warning_count', 0))
        meta_rows.append({{'variant_key': key, 'factor_name': factor.name, **params}})
    return values, warning_counts, pd.DataFrame(meta_rows)


_factor_log = io.StringIO()
with redirect_stdout(_factor_log), redirect_stderr(_factor_log):
    raw_factors, factor_warning_counts, variant_meta = build_factor_values(
        PROTOCAL['factor_parameter_space']
    )
    variant_meta = variant_meta.set_index('variant_key').loc[list(raw_factors)].reset_index()

    control_values = {{}}
    if 'roll' in PROTOCAL['controls']:
        control_values['roll'] = RollYieldFactor(
            **PROTOCAL['controls']['roll']
        ).compute(
            {{
                'term_structure': dataset.auxiliary['term_structure'],
                'main_panel': dataset.main_panel,
            }}
        )
    if 'momentum' in PROTOCAL['controls']:
        control_values['momentum'] = MomentumFactor(
            **PROTOCAL['controls']['momentum']
        ).compute(dataset.main_panel)
    if 'receipt' in PROTOCAL['controls']:
        control_values['receipt'] = ReceiptChange(
            **PROTOCAL['controls']['receipt']
        ).compute(
            {{
                'main_panel': dataset.main_panel,
                'warehouse_receipt': dataset.auxiliary['warehouse_receipt'],
            }}
        )

    label_specs = [
        LabelSpec(f'fwd_ret_{{h}}', horizon=h, min_valid_obs=h)
        for h in range(1, PROTOCAL['decay_max_horizon'] + 1)
    ]
    labels = LabelBuilder(label_specs, dataset).build().labels

ref_key = variant_key(PROTOCAL['reference_variant'])
if ref_key not in raw_factors:
    raise KeyError(f'参考变体 {{ref_key}} 不在因子网格中：{{list(raw_factors)}}')
ref_raw = raw_factors[ref_key]
raw_factors_clipped = {{
    name: values.clip(-PROTOCAL['clip'], PROTOCAL['clip'])
    for name, values in raw_factors.items()
}}
ref_values = raw_factors_clipped[ref_key]
ref_name = ref_key
eligible = dataset.universe.eligible

primary_label = f'fwd_ret_{{PROTOCAL["primary_horizon"]}}'
eval_frame = pd.concat(
    [
        ref_values.rename('factor'),
        labels[primary_label].rename('label'),
        eligible.rename('universe'),
    ],
    axis=1,
).sort_index().loc[str(PROTOCAL['research_start']):]

print(f'已计算 {{len(raw_factors)}} 个因子变体、{{labels.shape[1]}} 个未来收益标签；'
      f'参考变体为 {{ref_key}}。')
""")


def cell_factor_summary(cfg) -> str:
    return _md(r"""
from factors.evaluation.coverage import coverage_stats

# 变体级描述统计：覆盖、截面均值/离散度、极端值和警告数。
PARAM_COLUMNS = list(PROTOCAL['factor_parameter_space'])
_meta_indexed = variant_meta.set_index('variant_key')

_summary_rows = []
for key, values in raw_factors.items():
    valid = values.notna() & eligible
    row = {'变体': key}
    for column in PARAM_COLUMNS:
        row[column] = _meta_indexed.loc[key, column]
    row.update({
        '有效观测': int(valid.sum()),
        '覆盖率': float(valid.sum() / eligible.sum()) if eligible.sum() else np.nan,
        '截面均值': float(values.groupby(level='timestamp').mean().mean()),
        '截面标准差': float(values.groupby(level='timestamp').std().mean()),
        '|值|的99%分位': float(values.abs().quantile(0.99)),
        '警告数': int(factor_warning_counts[key]),
    })
    _summary_rows.append(row)
factor_summary = (
    pd.DataFrame(_summary_rows)
    .set_index('变体')
    .sort_values(PARAM_COLUMNS)
)
show_table(factor_summary, f'表 3.1  {len(factor_summary)} 个因子变体的覆盖与分布',
           decimals=4, max_rows=40)

stats = coverage_stats(df=eval_frame)
overall = stats['overall'].T.rename(columns={0: '值'})
by_product = stats['by_product']

overall_view = overall.loc[[
    'eligible_count', 'out_of_universe_count',
    'factor_valid_count', 'label_valid_count', 'joint_valid_count',
    'factor_coverage', 'label_coverage', 'joint_coverage',
]].rename(index={
    'eligible_count': '准入格子数',
    'out_of_universe_count': '池外格子数',
    'factor_valid_count': '因子有效',
    'label_valid_count': '标签有效',
    'joint_valid_count': '因子+标签联合有效',
    'factor_coverage': '因子覆盖率',
    'label_coverage': '标签覆盖率',
    'joint_coverage': '联合覆盖率',
})
_overall_display = overall_view.copy()
for _key in ('准入格子数', '池外格子数', '因子有效', '标签有效', '因子+标签联合有效'):
    _overall_display.loc[_key, '值'] = f'{int(overall_view.loc[_key, "值"]):,}'
for _key in ('因子覆盖率', '标签覆盖率', '联合覆盖率'):
    _overall_display.loc[_key, '值'] = f'{overall_view.loc[_key, "值"]:.2%}'
show_table(_overall_display, '表 3.2  参考变体的联合覆盖', decimals=None)

fig, axes = plt.subplots(1, 3, figsize=(15, 3.8))
_lo, _hi = ref_raw.quantile([0.005, 0.995])
axes[0].hist(ref_raw.dropna().clip(_lo, _hi), bins=60, color='#4c72b0', alpha=0.85)
axes[0].set_yscale('log')
axes[0].set_title('因子分布（log 频数，截断展示）')
axes[0].set_xlabel('因子值')
axes[0].set_ylabel('观测数（log）')

_cs_stats = ref_raw.groupby(level='timestamp').agg(
    median='median',
    q25=lambda series: series.quantile(0.25),
    q75=lambda series: series.quantile(0.75),
).resample('M').mean()
_cs_stats['iqr'] = _cs_stats['q75'] - _cs_stats['q25']
_cs_stats['median'].plot(ax=axes[1], label='截面中位数', color='#4c72b0')
_cs_stats['iqr'].plot(ax=axes[1], label='截面 IQR', color='#dd8452')
axes[1].set_title('截面中位数与 IQR（月度）')
axes[1].legend()

by_product['joint_coverage'].plot(kind='hist', bins=20, ax=axes[2],
                                  color='#55a868', alpha=0.85)
axes[2].set_title('分品种联合覆盖率分布')
axes[2].set_xlabel('联合覆盖率')
axes[2].set_ylabel('品种数')
show_fig(fig, dpi=PROTOCAL['presentation']['figure_dpi'])

display(Markdown(
    f'参考变体 `{ref_key}` 的联合覆盖率为 '
    f'{overall.loc["joint_coverage", "值"]:.2%}，'
    f'分品种覆盖率的 10%/50%/90% 分位分别为 '
    f'{by_product["joint_coverage"].quantile(0.1):.2%}/'
    f'{by_product["joint_coverage"].quantile(0.5):.2%}/'
    f'{by_product["joint_coverage"].quantile(0.9):.2%}。'
    '覆盖率低的品种更可能是上市晚、主力切换频繁或数据缺失，后续截面结论要避免被它们单独主导。'
))
""")


def cell_section4(cfg) -> str:
    p = cfg['protocol']
    return _md(f"""
## 4．单因子预测证据

三个层次，逐层收窄：

- **IC**：信号与未来收益的秩相关，回答“排序对不对”；
- **回归**：控制协议指定的参照因子后，信号系数是否仍显著，回答“有没有增量”；
- **衰减**：把预测期限从 1 日拉到 {p['decay_max_horizon']} 日，回答“信息在哪个期限最强、什么时候消失”。

所有推断共用同一组设定：`horizon={p['primary_horizon']}`、`min_obs={p['min_obs']}`、
Newey-West `max_lags={p['inference']['nw_max_lags']}`、
bootstrap `reps={p['inference']['bs_reps']}`、`seed={p['inference']['bs_seed']}`、
{p['inference']['bs_confidence_level']:.0%} 置信水平。参数来自 `PROTOCAL['inference']`，
不再写死在调用处。
""")


def cell_section42(cfg) -> str:
    return _md('### 4.2 回归分析：控制参照因子后还有没有增量？\n\n'
               + '\n'.join(cfg['section42_md']))


def cell_regression(cfg) -> str:
    return _md(r"""
from factors.evaluation.regression import regression_details

_CONTROL_NAMES = tuple(PROTOCAL['controls'])
_CONTROL_BLOCK_SPECS = [
    (label, tuple(names)) for label, names in PROTOCAL['control_blocks']
]
if _CONTROL_NAMES:
    eval_frame_controls = eval_frame.join(
        [control_values[name].rename(f'control_{name}') for name in _CONTROL_NAMES],
        how='outer',
    ).sort_index()
    # outer join 会把 universe 变成 object/float；回归组件要求严格布尔且无缺失。
    eval_frame_controls['universe'] = (
        eval_frame_controls['universe'].fillna(False).astype(bool)
    )
else:
    eval_frame_controls = eval_frame


def _fit(mode, controls, fit_intercept):
    frame = eval_frame_controls if _CONTROL_NAMES else eval_frame
    return regression_details(
        frame, mode,
        label_horizon=PROTOCAL['primary_horizon'],
        min_observations=PROTOCAL['min_obs'],
        control_columns=tuple(f'control_{name}' for name in controls),
        fit_intercept=fit_intercept,
        nw_max_lags=_inf['nw_max_lags'],
        bs_block_size=_inf['bs_block_size'],
        bs_seed=_inf['bs_seed'],
        bs_reps=_inf['bs_reps'],
        confidence_level=_inf['bs_confidence_level'],
    )


regression_models = {}
for _label, _names in _CONTROL_BLOCK_SPECS:
    regression_models[_label] = {
        'CS': _fit('cross_sectional', _names, True),
        'TS': _fit('time_series', _names, False),
    }

cs_reg_none = regression_models[_CONTROL_BLOCK_SPECS[0][0]]['CS']
ts_reg_none = regression_models[_CONTROL_BLOCK_SPECS[0][0]]['TS']


def _test_row(profile, controls, model, test, positive_ratio=np.nan):
    if test is None:
        return None
    ci = getattr(test, 'confidence_interval', (np.nan, np.nan))
    return {
        'profile': profile,
        'controls': controls,
        'model': model,
        'n_obs': getattr(test, 'n_observations', np.nan),
        'n_products': getattr(test, 'n_products', np.nan),
        'beta': getattr(test, 'estimate', np.nan),
        'se': getattr(test, 'standard_error', np.nan),
        't': getattr(test, 't_stat', np.nan),
        'p': getattr(test, 'p_value', np.nan),
        'ci_low': ci[0],
        'ci_high': ci[1],
        'positive_ratio': positive_ratio,
    }


def _summary_row(profile, controls, model, summary):
    return {
        'profile': profile,
        'controls': controls,
        'model': model,
        'n_obs': summary.n_valid,
        'n_products': summary.n_valid,
        'beta': summary.mean,
        'se': np.nan,
        't': np.nan,
        'p': np.nan,
        'ci_low': np.nan,
        'ci_high': np.nan,
        'positive_ratio': summary.positive_ratio,
    }


_reg_rows = []
for _label, _names in _CONTROL_BLOCK_SPECS:
    _cs_rst = regression_models[_label]['CS']
    _ts_rst = regression_models[_label]['TS']
    _reg_rows.append(_test_row(
        'CS', _label, 'CS 截面均值', _cs_rst.factor_beta_mean_test,
        _cs_rst.factor_beta_summary.positive_ratio,
    ))
    _reg_rows.append(_summary_row(
        'TS', _label, 'TS 分品种均值', _ts_rst.factor_beta_summary,
    ))
    _reg_rows.append(_test_row(
        'TS', _label, 'TS pooled：product FE', _ts_rst.pooled_product_fe,
    ))
    _reg_rows.append(_test_row(
        'TS', _label, 'TS pooled：product×time FE', _ts_rst.pooled_product_timestamp_fe,
    ))
reg_table = pd.DataFrame([row for row in _reg_rows if row is not None])
reg_table = reg_table.set_index(['profile', 'controls', 'model'])
reg_table = reg_table[[
    'n_obs', 'n_products', 'beta', 'se', 't', 'p',
    'ci_low', 'ci_high', 'positive_ratio',
]]
show_table(reg_table, f'表 4.2  回归系数汇总（主期限 {PROTOCAL["primary_horizon"]} 日）', decimals=4)

roll_w = PROTOCAL['complementarity']['rolling_window']
roll_min = PROTOCAL['complementarity']['rolling_min_periods']

fig, axes = plt.subplots(2, 2, figsize=(13, 6))
_cs_beta = cs_reg_none.factor_coefficients.dropna()
_cs_beta_roll = _cs_beta.rolling(roll_w, min_periods=roll_min).median()
_cs_beta_roll.plot(ax=axes[0, 0], color='#4c72b0')
axes[0, 0].axhline(0, color='grey', linewidth=0.7)
axes[0, 0].set_title(f'CS：滚动 {roll_w} 日中位数 beta（无控制）')

_hist_lo, _hist_hi = _cs_beta.quantile([0.005, 0.995])
axes[0, 1].hist(_cs_beta.clip(_hist_lo, _hist_hi), bins=40,
                color='#4c72b0', alpha=0.85)
axes[0, 1].axvline(0, color='grey', linewidth=0.7)
axes[0, 1].set_title('CS：逐日 beta 分布（无控制，截断展示）')

_ts_beta = pd.Series({
    name: result.estimate for name, result in ts_reg_none.per_product_results.items()
}).dropna()
_ts_t = pd.Series({
    name: result.t_stat for name, result in ts_reg_none.per_product_results.items()
}).dropna()
_ts_beta.plot(kind='hist', bins=30, ax=axes[1, 0], color='#55a868', alpha=0.85)
axes[1, 0].axvline(_ts_beta.mean(), color='#d62728', linewidth=1.0,
                   label=f'均值 {_ts_beta.mean():.3f}')
axes[1, 0].set_title('TS：分品种 beta 分布（无控制）')
axes[1, 0].legend()

_ts_t.plot(kind='hist', bins=30, ax=axes[1, 1], color='#c44e52', alpha=0.85)
axes[1, 1].axvline(0, color='grey', linewidth=0.7)
axes[1, 1].set_title('TS：分品种 t 值分布（无控制）')
show_fig(fig, dpi=PROTOCAL['presentation']['figure_dpi'])

_lines = []
for _label, _ in _CONTROL_BLOCK_SPECS:
    _cs = reg_table.loc[('CS', _label, 'CS 截面均值')]
    _ts = reg_table.loc[('TS', _label, 'TS pooled：product FE')]
    _lines.append(
        f'**{_label}**：CS 截面均值 beta {_cs["beta"]:.6f}'
        f'（p={_cs["p"]:.3f}，正系数占比 {_cs["positive_ratio"]:.1%}），'
        f'TS product-FE t = {_ts["t"]:.2f}。'
    )
display(Markdown(
    '回归结果（系数符号与显著性要一起看）：\n\n'
    + '\n\n'.join(_lines)
    + '\n\n如果加入参照因子后系数明显变小甚至变号，说明本因子更多是在替代而不是补充；'
      '如果系数基本不变、显著性保留，才更接近“增量信息”。'
))
""")


def cell_section5_intro(cfg) -> str:
    p = cfg['protocol']
    return _md(f"""
## 5．组合实验：两种收获范式

同一个信号，两种映射：

- **CS（market rank long-short）**：逐日截面排名，做多排名靠前、做空排名靠后，市场去均值，目标 gross=1；
- **TS（time-series inverse-vol + target-vol）**：逐品种按信号方向配置，逆波动率定仓位，再用协方差估计把组合目标波动率缩放到 {p['risk']['target_volatility']:.0%}，受 `max_gross={p['max_gross']}`、单品种 `max_product_weight={p['max_product_weight']}` 约束。

两种组合共用同一个研究窗口、同一个调仓周期（{p['primary_horizon']} 日）、同一个成本假设（单边 {p['cost_rate'] * 1e4:g} bp）。
这不是“哪个更好”的竞赛，而是同一信号在不同收获范式下的行为差异。
""")


def cell_performance(cfg) -> str:
    p = cfg['protocol']
    return _md(f"""
def _perf_rows(result, profile):
    rows = []
    mean_turnover = float(result.turnover.mean())
    exposures = result.exposures
    mean_gross = float(exposures['gross_exposure'].mean()) if 'gross_exposure' in exposures else np.nan
    mean_active = float(exposures['active_count'].mean()) if 'active_count' in exposures else np.nan
    for return_type in ('gross', 'proxy_net'):
        perf = result.performance.loc[return_type]
        rows.append({{
            'profile': profile,
            'return_type': return_type,
            'total_return': perf['total_return'],
            'cagr': perf['cagr'],
            'annualized_volatility': perf['annualized_volatility'],
            'sharpe': perf['sharpe'],
            'max_drawdown': perf['max_drawdown'],
            'n_periods': int(perf['n_periods']),
            'mean_turnover': mean_turnover,
            'annualized_turnover': mean_turnover * PROTOCAL['annualization_factor'],
            'mean_gross': mean_gross,
            'mean_active_count': mean_active,
        }})
    return rows

perf_table = pd.DataFrame(
    _perf_rows(cs_ref_result, 'CS') + _perf_rows(ts_ref_result, 'TS')
).set_index(['profile', 'return_type'])
show_table(perf_table, '表 5.2  参考组合绩效', decimals=4)

def _period_metrics(values):
    values = values.dropna()
    n = len(values)
    total = float((1 + values).prod() - 1)
    cagr = float((1 + total) ** (PROTOCAL['annualization_factor'] / n) - 1) if n else np.nan
    vol = float(values.std(ddof=1) * np.sqrt(PROTOCAL['annualization_factor']))
    std = values.std(ddof=1)
    sharpe = float(values.mean() / std * np.sqrt(PROTOCAL['annualization_factor'])) if std else np.nan
    nav = (1 + values).cumprod()
    mdd = float((nav / nav.cummax() - 1).min())
    return {{
        'n_periods': n,
        'total_return': total,
        'cagr': cagr,
        'annualized_volatility': vol,
        'sharpe': sharpe,
        'max_drawdown': mdd,
    }}

_period_rows = []
for profile, result in (('CS', cs_ref_result), ('TS', ts_ref_result)):
    ret = result.portfolio_returns['proxy_net_return']
    for start_year, end_year in PROTOCAL['performance_periods']:
        window = ret.loc[f'{{start_year}}':f'{{end_year}}']
        _period_rows.append({{
            'profile': profile,
            'period': f'{{start_year}}-{{end_year}}',
            **_period_metrics(window),
        }})
period_table = pd.DataFrame(_period_rows).set_index(['profile', 'period'])
show_table(period_table, '表 5.3  分时期 proxy_net 绩效', decimals=4)

fig, axes = plt.subplots(2, 2, figsize=(13, 6), sharex=True)
for j, (profile, result) in enumerate((('CS', cs_ref_result), ('TS', ts_ref_result))):
    nav = result.nav
    nav['gross_nav'].plot(ax=axes[0, j], label='gross', color='#4c72b0')
    nav['proxy_net_nav'].plot(ax=axes[0, j], label='proxy_net', color='#dd8452')
    axes[0, j].set_title(f'{{profile}}：NAV')
    axes[0, j].legend()

    drawdown = nav['proxy_net_nav'] / nav['proxy_net_nav'].cummax() - 1.0
    drawdown.plot(ax=axes[1, j], color='#c44e52')
    axes[1, j].fill_between(drawdown.index, drawdown.values, 0, color='#c44e52', alpha=0.25)
    axes[1, j].set_title(f'{{profile}}：proxy_net 回撤')
    axes[1, j].set_ylabel('drawdown')
show_fig(fig, dpi=PROTOCAL['presentation']['figure_dpi'])

display(Markdown(
    f'CS 的 proxy_net Sharpe 为 {{perf_table.loc[("CS", "proxy_net"), "sharpe"]:.3f}}，'
    f'CAGR {{perf_table.loc[("CS", "proxy_net"), "cagr"]:.2%}}，'
    f'最大回撤 {{perf_table.loc[("CS", "proxy_net"), "max_drawdown"]:.2%}}；'
    f'TS 分别为 {{perf_table.loc[("TS", "proxy_net"), "sharpe"]:.3f}}、'
    f'{{perf_table.loc[("TS", "proxy_net"), "cagr"]:.2%}}、'
    f'{{perf_table.loc[("TS", "proxy_net"), "max_drawdown"]:.2%}}。'
    'CS 与 TS 的差异同时来自信号映射、风险缩放和约束，不能单独归因于“因子在截面/时序上更强”。'
    f'若 CS 在前几年因截面准入品种少于 {{PROTOCAL["min_products"]}} 个而基本空仓，'
    '那段 NAV 是平的，属于约束生效，不是策略表现。'
))
""")


def cell_section52(cfg) -> str:
    stress = ', '.join(str(x) for x in cfg['protocol']['cost_stress_bps'])
    return _md(f"""
### 5.2 换手、总敞口与成本压力

换手是这套研究最脆弱的地方：当前成本是单一费率的线性代理，没有建模滑点、移仓换月和
品种间费率差异。因此本节不只要报告“平均换手”，还要把它换算成**年化成本拖累**，
并给出 {stress} bp 四档压力。表中的 `cost_drag_*` 是线性近似；实际 `gross` 与
`proxy_net` 的 CAGR 差还包含复利和调仓时点效应，可与表 5.2 对照。

新增两列 `turnover_per_gross` 与 `monthly_turnover_ratio_std`：前者是研究期内
`Σ换手 / Σ总敞口`（你补充材料里讨论的 0.2 口径），后者是该比值按月汇总后的离散度。
这两个指标把“交易强度”放到持仓规模背景下，便于四个因子横向比较；它们不是纯因子
稳定性指标，分子里仍包含波动率缩放、总敞口升降和品种池退出带来的交易。
""")


def cell_turnover(cfg) -> str:
    return _md(r"""
turnover_rows = []
for profile, result in (('CS', cs_ref_result), ('TS', ts_ref_result)):
    mean_turnover = float(result.turnover.mean())
    gross = result.exposures['gross_exposure']
    mean_gross = float(gross.mean())
    monthly_turnover = result.turnover.resample('M').sum()
    monthly_gross = gross.resample('M').sum()
    monthly_ratio = (monthly_turnover / monthly_gross).replace([np.inf, -np.inf], np.nan)
    row = {
        'profile': profile,
        'mean_turnover': mean_turnover,
        'annualized_turnover': mean_turnover * PROTOCAL['annualization_factor'],
        'mean_gross': mean_gross,
        'max_gross': float(gross.max()),
        'mean_active_count': float(result.exposures['active_count'].mean()),
        'turnover_per_gross': float(result.turnover.sum() / gross.sum()),
        'monthly_turnover_ratio_std': float(monthly_ratio.std(ddof=1)),
    }
    for bps in PROTOCAL['cost_stress_bps']:
        row[f'cost_drag_{bps}bp'] = (
            PROTOCAL['annualization_factor']
            * (bps / 10000.0)
            * mean_turnover
            * mean_gross
        )
    turnover_rows.append(row)
turnover_table = pd.DataFrame(turnover_rows).set_index('profile')
show_table(turnover_table, '表 5.4  换手、成本拖累与单位敞口交易强度', decimals=4)

fig, axes = plt.subplots(2, 3, figsize=(15, 6), sharex=True)
for i, (profile, result) in enumerate((('CS', cs_ref_result), ('TS', ts_ref_result))):
    exposures = result.exposures
    gross_month = exposures['gross_exposure'].resample('M').mean()
    turnover_month = result.turnover.resample('M').sum()
    gross_sum_month = exposures['gross_exposure'].resample('M').sum()
    turnover_ratio = turnover_month / gross_sum_month
    active_month = exposures['active_count'].resample('M').mean()

    gross_month.plot(ax=axes[i, 0], color='#4c72b0')
    axes[i, 0].set_title(f'{profile}：月度平均 gross')
    axes[i, 0].set_ylabel('gross')

    turnover_ratio.plot(ax=axes[i, 1], color='#dd8452')
    axes[i, 1].set_title(f'{profile}：月度 turnover / gross')
    axes[i, 1].set_ylabel('ratio')

    active_month.plot(ax=axes[i, 2], color='#55a868')
    axes[i, 2].set_title(f'{profile}：月度平均持仓数')
    axes[i, 2].set_ylabel('品种数')
show_fig(fig, dpi=PROTOCAL['presentation']['figure_dpi'])

_bps_text = '、'.join(str(x) for x in PROTOCAL['cost_stress_bps'])
display(Markdown(
    f'CS 平均换手 {turnover_table.loc["CS", "mean_turnover"]:.4f}，'
    f'年化约 {turnover_table.loc["CS", "annualized_turnover"]:.1f} 倍 gross，'
    f'单位敞口交易强度 {turnover_table.loc["CS", "turnover_per_gross"]:.3f}，'
    f'3 bp 成本拖累约 {turnover_table.loc["CS", "cost_drag_3bp"]:.2%}；'
    f'TS 平均换手 {turnover_table.loc["TS", "mean_turnover"]:.4f}，'
    f'年化约 {turnover_table.loc["TS", "annualized_turnover"]:.1f} 倍 gross，'
    f'单位敞口交易强度 {turnover_table.loc["TS", "turnover_per_gross"]:.3f}，'
    f'3 bp 成本拖累约 {turnover_table.loc["TS", "cost_drag_3bp"]:.2%}。'
    f'压力档为 {_bps_text} bp；成本翻倍时拖累大致按比例放大。'
    '这不是“参数敏感性”，而是对成本假设的直接压力测试；换月成本仍未计入。'
))
""")


def cell_anchor(cfg) -> str:
    return _md(r"""
from factors.diagnostic_portfolio.robustness import run_anchor_robustness

anchor_results = {}
with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
    for profile, spec in (('CS', cs_spec), ('TS', ts_spec)):
        anchor_results[profile] = run_anchor_robustness(
            signal=ref_signal,
            dataset=dataset,
            spec=spec,
            n_anchors=PROTOCAL['anchor_n_anchors'],
        )

_anchor_rows = {}
for profile, results in anchor_results.items():
    _anchor_rows[profile] = {
        result.offset: result.proxy_net_sharpe for result in results
    }
anchor_table = pd.DataFrame(_anchor_rows).T
anchor_table.columns = [f'phase_{offset}' for offset in anchor_table.columns]
_phase_columns = [
    column for column in anchor_table.columns if column.startswith('phase_')
]
# 先只在 phase 列上聚合，避免把 mean/std 再算进 min/max（模板原写法会这样）。
anchor_table['mean'] = anchor_table[_phase_columns].mean(axis=1)
anchor_table['std'] = anchor_table[_phase_columns].std(axis=1, ddof=1)
anchor_table['min'] = anchor_table[_phase_columns].min(axis=1)
anchor_table['max'] = anchor_table[_phase_columns].max(axis=1)
anchor_table['range'] = anchor_table['max'] - anchor_table['min']
show_table(anchor_table, f'表 5.5  调仓相位下的 proxy_net Sharpe'
                        f'（{PROTOCAL["anchor_n_anchors"]} 个均匀相位）', decimals=4)

fig, axes = plt.subplots(1, 2, figsize=(11, 3.5), sharey=False)
for ax, (profile, results) in zip(axes, anchor_results.items()):
    offsets = [result.offset for result in results]
    sharpes = [result.proxy_net_sharpe for result in results]
    colors = ['#4c72b0' if value >= 0 else '#c44e52' for value in sharpes]
    ax.bar([str(offset) for offset in offsets], sharpes, color=colors)
    ax.axhline(0, color='black', linewidth=0.8)
    ax.set_title(f'{profile}：不同调仓相位的 Sharpe')
    ax.set_xlabel('anchor offset（交易日）')
    ax.set_ylabel('proxy_net Sharpe')
show_fig(fig, dpi=PROTOCAL['presentation']['figure_dpi'])

display(Markdown(
    f'CS 的 Sharpe 相位极差为 {anchor_table.loc["CS", "range"]:.3f}，'
    f'TS 为 {anchor_table.loc["TS", "range"]:.3f}。'
    f'相位按 `linspace(0, interval-1, {PROTOCAL["anchor_n_anchors"]})` 均匀选取，'
    f'主期限 {PROTOCAL["primary_horizon"]} 日时覆盖整个调仓周期。若极差与均值同量级，应把“相位选择”视为研究结论的'
    '一部分，而不是噪声；后续实盘调仓日不能按回测最优相位挑。'
))
""")


def cell_section6(cfg) -> str:
    return _md('## 6．互补性分析\n\n' + '\n'.join(cfg['section6_md']))


def cell_complementarity(cfg) -> str:
    return _md(r"""
_factors_df = pd.concat(
    [
        ref_values.rename(ref_name),
        *[
            control_values[name].rename(name)
            for name in PROTOCAL['complementarity_targets']
        ],
    ],
    axis=1,
    join='outer',
).sort_index().loc[str(PROTOCAL['research_start']):]

signal_corr = _factors_df.groupby(level='timestamp').apply(
    lambda frame: frame.corr(method='spearman')
)
_signal_corr_pairs = signal_corr.unstack()


def _rank_ic_series(values, mode):
    frame = pd.concat(
        [
            values.rename('factor'),
            labels[primary_label].rename('label'),
            eligible.rename('universe'),
        ],
        axis=1,
    ).sort_index().loc[str(PROTOCAL['research_start']):]
    _, rank_rst = ic_details(
        frame, mode, PROTOCAL['primary_horizon'], PROTOCAL['min_obs'],
        annualization_factor=PROTOCAL['annualization_factor'],
    )
    return rank_rst.ic


ic_series_by_profile = {
    profile: {
        'reference': _rank_ic_series(ref_values, mode),
        **{
            name: _rank_ic_series(control_values[name], mode)
            for name in PROTOCAL['complementarity_targets']
        },
    }
    for profile, mode in (('CS', 'cross_sectional'), ('TS', 'time_series'))
}

comparison_signals = {
    name: replace(
        presets.base_signal,
        name=name,
        factor_name=name,
        values=control_values[name],
    )
    for name in PROTOCAL['complementarity_targets']
}
comparison_results = {}
with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
    for profile, spec in (('CS', cs_spec), ('TS', ts_spec)):
        for name, cmp_signal in comparison_signals.items():
            comparison_results[(profile, name)] = DiagnosticPortfolioExperimentRunner(
                signal=cmp_signal, dataset=dataset, spec=spec
            ).run()

_position_rows, _position_series = [], {}
for profile in ('CS', 'TS'):
    ref_w = as_weight_frame(
        cs_ref_result.target_weights if profile == 'CS' else ts_ref_result.target_weights
    ).loc[str(PROTOCAL['research_start']):]
    for name in comparison_signals:
        cmp_w = as_weight_frame(
            comparison_results[(profile, name)].target_weights
        ).loc[str(PROTOCAL['research_start']):]
        ref_w_, cmp_w_ = ref_w.align(cmp_w, join='inner')
        daily_corr = ref_w_.corrwith(cmp_w_, axis=1)
        _position_series[(profile, name)] = daily_corr
        _position_rows.append({
            'profile': profile,
            'comparison': name,
            'mean_position_corr': float(daily_corr.mean()),
            'median_position_corr': float(daily_corr.median()),
            'n_obs': int(daily_corr.notna().sum()),
        })
position_corr_table = pd.DataFrame(_position_rows).set_index(['profile', 'comparison'])

_return_rows, _return_series = [], {}
for profile in ('CS', 'TS'):
    ref_ret = (cs_ref_result if profile == 'CS' else ts_ref_result
               ).portfolio_returns['proxy_net_return']
    ref_ret = ref_ret.loc[str(PROTOCAL['research_start']):]
    for name in comparison_signals:
        cmp_ret = comparison_results[(profile, name)
                                     ].portfolio_returns['proxy_net_return']
        cmp_ret = cmp_ret.loc[str(PROTOCAL['research_start']):]
        pair = pd.concat(
            [ref_ret.rename('reference'), cmp_ret.rename('comparison')], axis=1
        ).dropna()
        daily_corr = pair['reference'].rolling(
            PROTOCAL['complementarity']['rolling_window'],
            min_periods=PROTOCAL['complementarity']['rolling_min_periods'],
        ).corr(pair['comparison'])
        _return_series[(profile, name)] = daily_corr
        _return_rows.append({
            'profile': profile,
            'comparison': name,
            'return_corr': float(pair['reference'].corr(pair['comparison'])),
            'both_negative_fraction': float(
                ((pair['reference'] < 0) & (pair['comparison'] < 0)).mean()
            ),
            'independence_baseline': float(
                (pair['reference'] < 0).mean() * (pair['comparison'] < 0).mean()
            ),
            'n_obs': int(len(pair)),
        })
return_corr_table = pd.DataFrame(_return_rows).set_index(['profile', 'comparison'])

_ic_corr_rows = []
for profile, series_by_name in ic_series_by_profile.items():
    ref_ic = series_by_name['reference']
    for name in comparison_signals:
        pair = pd.concat(
            [ref_ic.rename('reference'), series_by_name[name].rename('comparison')],
            axis=1,
        ).dropna()
        _ic_corr_rows.append({
            'profile': profile,
            'comparison': name,
            'ic_series_corr': float(pair['reference'].corr(pair['comparison'])),
        })
ic_corr_table = pd.DataFrame(_ic_corr_rows).set_index(['profile', 'comparison'])

_signal_corr_mean = {
    name: float(_signal_corr_pairs.loc[:, (ref_name, name)].mean())
    for name in comparison_signals
}
complementarity_table = return_corr_table.copy()
complementarity_table['mean_position_corr'] = position_corr_table['mean_position_corr']
complementarity_table['ic_series_corr'] = ic_corr_table['ic_series_corr']
complementarity_table['signal_rank_corr'] = [
    _signal_corr_mean[name] for _, name in complementarity_table.index
]
complementarity_table = complementarity_table[[
    'signal_rank_corr', 'ic_series_corr', 'mean_position_corr',
    'return_corr', 'both_negative_fraction', 'independence_baseline', 'n_obs',
]]
show_table(complementarity_table, '表 6.1  四种相关性与共同亏损', decimals=4)

fig, axes = plt.subplots(2, 2, figsize=(14, 6), sharex=True)
for j, profile in enumerate(('CS', 'TS')):
    for name in comparison_signals:
        _signal_corr_pairs.loc[:, (ref_name, name)].rolling(
            PROTOCAL['complementarity']['rolling_window'],
            min_periods=PROTOCAL['complementarity']['rolling_min_periods'],
        ).mean().plot(ax=axes[0, j], label=name)
    axes[0, j].axhline(0, color='grey', linewidth=0.7)
    axes[0, j].set_title(f'{profile}：滚动信号 Rank 相关')
    axes[0, j].legend(fontsize=8)

    for name in comparison_signals:
        _return_series[(profile, name)].plot(ax=axes[1, j], label=name)
    axes[1, j].axhline(0, color='grey', linewidth=0.7)
    axes[1, j].set_title(f'{profile}：滚动净收益相关')
    axes[1, j].legend(fontsize=8)
show_fig(fig, dpi=PROTOCAL['presentation']['figure_dpi'])

_lines = []
for profile in ('CS', 'TS'):
    for name in comparison_signals:
        _lines.append(
            f'{profile} vs {name}：`return_corr` '
            f'{complementarity_table.loc[(profile, name), "return_corr"]:.3f}，'
            f'`signal_rank_corr` '
            f'{complementarity_table.loc[(profile, name), "signal_rank_corr"]:.3f}'
        )
display(Markdown(
    '\n\n'.join(_lines)
    + '\n\n低相关只说明“有分散化潜力”；是否值得合成，还要看新因子的预测质量和权重，'
      '不能只看相关系数。'
))
""")


def cell_section71(cfg) -> str:
    return _md("""
### 7.1 样本内参数扫描：变体 × horizon

热力图的行是调仓周期、列是因子变体轴，数值是 10 个**均匀相位**的
`proxy_net Sharpe` 均值。颜色越红越好，越绿越差；同一列中不同行的差异反映
“调仓周期是否重要”，同一行中不同列的差异反映“因子参数是否重要”。

相位不再是连续 offset 0..9，而是对每个持有期用 `linspace(0, h-1, 10)` 均匀覆盖
整个调仓周期——连续 offset 对 h>10 只覆盖周期前端，容易把相位运气误读成参数效应。
完整结果放附录；正文只保留每模式最优参数与参考参数的对照。
""")


def cell_scan(cfg) -> str:
    p = cfg['protocol']
    heat = p['scan_presentation']
    prep = ''
    if heat['x'] == 'dte_band' or 'dte_band' in heat['facet_rows'] + heat['facet_cols']:
        if cfg['kind'] == 'roll_yield':
            prep = """plot_data['dte_band'] = (
    plot_data['near_dte_min'].astype(str) + '-'
    + plot_data['far_dte_max'].astype(str)
)"""
        else:
            prep = """plot_data['dte_band'] = plot_data['dte'].map(
    lambda value: f'{value[0]}-{value[1]}'
)"""
    return _md(f"""
from factors.diagnostic_portfolio.robustness import (
    _resolve_timeline, _generate_anchor_offsets,
)

SCAN_VARIANTS = list(raw_factors_clipped)
SCAN_HORIZONS = list(PROTOCAL['horizons'])
scan_timeline = _resolve_timeline(
    dataset,
    start=pd.Timestamp(PROTOCAL['research_start']),
    end=pd.Timestamp(PROTOCAL['end_date']),
)
scan_specs = {{'CS': cs_spec, 'TS': ts_spec}}
scan_tasks = [
    (mode, variant, horizon)
    for mode in ('CS', 'TS')
    for variant in SCAN_VARIANTS
    for horizon in SCAN_HORIZONS
]


def run_scan_task(task):
    \"\"\"运行一组 (mode, variant, horizon) 的均匀相位诊断组合。\"\"\"
    mode, variant, horizon = task
    signal = replace(
        presets.base_signal,
        name=variant,
        factor_name=variant,
        values=raw_factors_clipped[variant],
    )
    offsets = _generate_anchor_offsets(
        scan_timeline, horizon, PROTOCAL['scan_n_anchors']
    )
    sharpes, cagrs = [], []
    for offset in offsets:
        base_spec = scan_specs[mode]
        spec = replace(
            base_spec,
            rebalance=replace(
                base_spec.rebalance,
                interval=horizon,
                anchor=scan_timeline[int(offset)],
            ),
        )
        result = DiagnosticPortfolioExperimentRunner(
            signal=signal, dataset=dataset, spec=spec
        ).run()
        perf = result.performance.loc['proxy_net']
        sharpes.append(float(perf['sharpe']))
        cagrs.append(float(perf['cagr']))
    return {{
        'mode': mode,
        'variant': variant,
        'horizon': horizon,
        'sharpe_mean': float(np.mean(sharpes)),
        'sharpe_std': float(np.std(sharpes, ddof=1)) if len(sharpes) > 1 else 0.0,
        'sharpe_min': float(np.min(sharpes)),
        'sharpe_max': float(np.max(sharpes)),
        'cagr_mean': float(np.mean(cagrs)),
        'n_phases': len(sharpes),
    }}


with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
    task_stream = Parallel(
        n_jobs=PROTOCAL['scan_n_jobs'],
        batch_size=PROTOCAL['scan_batch_size'],
        return_as='generator',
    )(delayed(run_scan_task)(task) for task in scan_tasks)
    scan_rows = list(tqdm(task_stream, total=len(scan_tasks), disable=True))

scan_df = pd.DataFrame(scan_rows).set_index(['mode', 'variant', 'horizon'])
print(f'参数扫描完成：{{len(scan_df)}} 组，'
      f'每组 {{PROTOCAL["scan_n_anchors"]}} 个均匀相位（不足时自动截断）。')

_best_rows = []
for mode in ('CS', 'TS'):
    sub = scan_df.xs(mode, level='mode')
    best_idx = sub['sharpe_mean'].idxmax()
    ref_idx = (ref_key, PROTOCAL['primary_horizon'])
    if ref_idx not in sub.index:
        raise KeyError(f'参考参数 {{ref_idx}} 不在扫描结果中。')
    for label, idx in (('最优', best_idx), ('参考', ref_idx)):
        _best_rows.append({{
            'mode': mode,
            '参数': label,
            'variant': idx[0],
            'horizon': idx[1],
            'sharpe_mean': sub.loc[idx, 'sharpe_mean'],
            'sharpe_std': sub.loc[idx, 'sharpe_std'],
            'sharpe_min': sub.loc[idx, 'sharpe_min'],
            'sharpe_max': sub.loc[idx, 'sharpe_max'],
            'cagr_mean': sub.loc[idx, 'cagr_mean'],
        }})
best_scan_table = pd.DataFrame(_best_rows).set_index(['mode', '参数'])
show_table(best_scan_table, '表 7.1  每模式最优参数与参考参数', decimals=4)

# ---- 热力图：按协议分面，每个 mode 一张图 ----
HEAT = PROTOCAL['scan_presentation']
plot_data = scan_df.reset_index().merge(
    variant_meta, left_on='variant', right_on='variant_key', how='left'
)
{prep}

row_values = HEAT['row_order'] if HEAT['facet_rows'] else [None]
col_values = HEAT['col_order'] if HEAT['facet_cols'] else [None]
present_x = [value for value in HEAT['x_order'] if value in plot_data[HEAT['x']].unique()]
vabs = float(np.nanmax(np.abs(scan_df['sharpe_mean'].to_numpy())))
vabs = max(vabs, 1e-9)

for mode in ('CS', 'TS'):
    fig, axes = plt.subplots(
        len(row_values), len(col_values),
        figsize=HEAT['figsize'], squeeze=False,
    )
    for i, row_value in enumerate(row_values):
        for j, col_value in enumerate(col_values):
            ax = axes[i, j]
            subset = plot_data[plot_data['mode'] == mode]
            if row_value is not None:
                subset = subset[subset[HEAT['facet_rows'][0]] == row_value]
            if col_value is not None:
                subset = subset[subset[HEAT['facet_cols'][0]] == col_value]
            heat = (
                subset.pivot(index='horizon', columns=HEAT['x'], values='sharpe_mean')
                .reindex(index=SCAN_HORIZONS, columns=present_x)
            )
            image = ax.imshow(
                heat.to_numpy(), aspect='auto', origin='lower', cmap='RdYlGn_r',
                vmin=-vabs, vmax=vabs,
            )
            ax.set_xticks(range(len(present_x)), present_x)
            ax.set_yticks(range(len(SCAN_HORIZONS)), SCAN_HORIZONS)
            ax.set_xlabel(HEAT['x'])
            ax.set_ylabel('horizon（调仓周期，交易日）')
            title = f'{{mode}}'
            if row_value is not None:
                title += f' | {{HEAT["facet_rows"][0]}}={{row_value}}'
            if col_value is not None:
                title += f' | {{HEAT["facet_cols"][0]}}={{col_value}}'
            ax.set_title(title)
            for row, col in np.ndindex(heat.shape):
                value = heat.iat[row, col]
                if np.isnan(value):
                    continue
                ax.text(
                    col, row, f'{{value:.2f}}', ha='center', va='center', fontsize=7,
                    color='black' if abs(value) < 0.6 * vabs else 'white',
                )
    fig.suptitle(
        f'{{FACTOR_DISPLAY_NAME}}：proxy_net Sharpe'
        f'（{{PROTOCAL["scan_n_anchors"]}} 个均匀相位的均值）',
        fontsize=13,
    )
    fig.colorbar(image, ax=axes.ravel().tolist(), shrink=0.7, label='mean proxy_net Sharpe')
    show_fig(fig, dpi=PROTOCAL['presentation']['figure_dpi'])

for mode in ('CS', 'TS'):
    display(Markdown(
        f'{{mode}} 样本内最优为 `{{best_scan_table.loc[(mode, "最优"), "variant"]}}`、'
        f'horizon={{best_scan_table.loc[(mode, "最优"), "horizon"]}}，'
        f'Sharpe {{best_scan_table.loc[(mode, "最优"), "sharpe_mean"]:.3f}}；'
        f'参考参数 {{best_scan_table.loc[(mode, "参考"), "sharpe_mean"]:.3f}}。'
        '最优参数只用于观察敏感性；不能因为样本内更高就把参考参数改成最优参数。'
    ))
""")


def cell_section72(cfg) -> str:
    return _md('### 7.2 Walk-forward：研究规则本身也要接受时间验证\n\n'
               + '\n'.join(cfg['section72_md']))


def cell_folds(cfg) -> str:
    return _md(r"""
from factors.common import walk_forward_split
from factors.diagnostic_portfolio.experiment import build_global_timeline

timeline_dataset = build_global_timeline(
    dataset.main_panel.loc[str(PROTOCAL['research_start']):]
)
folds = walk_forward_split(
    timeline_dataset,
    train_size=pd.DateOffset(years=PROTOCAL['walk_forward']['train_years']),
    validation_size=(
        None if PROTOCAL['walk_forward']['validation_years'] == 0
        else pd.DateOffset(years=PROTOCAL['walk_forward']['validation_years'])
    ),
    test_size=pd.DateOffset(years=PROTOCAL['walk_forward']['test_years']),
    mode=PROTOCAL['walk_forward']['mode'],
    embargo=PROTOCAL['walk_forward']['embargo'],
)
fold_table = pd.DataFrame([
    {
        'fold': index,
        'train_start': fold.train[0].date(),
        'train_end': fold.train[-1].date(),
        'test_start': fold.test[0].date(),
        'test_end': fold.test[-1].date(),
        'n_train': len(fold.train),
        'n_test': len(fold.test),
    }
    for index, fold in enumerate(folds)
]).set_index('fold')
show_table(fold_table, '表 7.2  Walk-forward 折叠划分', decimals=None, max_rows=25)

assert fold_table['test_start'].min().year == PROTOCAL['first_test_year']
assert fold_table['test_end'].max().year == PROTOCAL['last_test_year']
display(Markdown(
    f'共 {len(folds)} 个折叠；首个测试年 {fold_table["test_start"].min().year}，'
    f'最后测试年 {fold_table["test_end"].max().year}。'
    '训练期与测试期不重叠，测试期之间按全局交易日顺延。'
))
""")


def cell_walk_forward(cfg) -> str:
    return _md(r"""
from factors.diagnostic_portfolio.models import DiagnosticSignal
from factors.scanning import gen_candidate_grid

experiment_param_space = {'interval': PROTOCAL['horizons']}
candidates = gen_candidate_grid({
    'variant': list(raw_factors_clipped.keys()),
    **experiment_param_space,
})

SELECTION_VARIANTS = tuple(PROTOCAL['walk_forward']['selection_rules'])
SELECTION_N_ANCHORS = int(PROTOCAL['walk_forward']['selection_n_anchors'])
LOOKBACK_PARAM = PROTOCAL['walk_forward']['lookback_parameter']
LOOKBACK_INTERVAL_RATIO = PROTOCAL['walk_forward']['lookback_interval_ratio']
if LOOKBACK_PARAM is not None:
    VARIANT_LOOKBACK = variant_meta.set_index('variant_key')[LOOKBACK_PARAM]
else:
    VARIANT_LOOKBACK = pd.Series(dtype='float64')


def _run_sharpe(signal, spec):
    result = DiagnosticPortfolioExperimentRunner(
        signal=signal, dataset=dataset, spec=spec
    ).run()
    return float(result.performance.loc['proxy_net', 'sharpe'])


def run_fold(fold_index, fold):
    '''训练期按协议规则选参，测试期各跑一次，返回选择结果与测试权重。'''
    train_start, train_end = fold.train[0], fold.train[-1]
    test_start, test_end = fold.test[0], fold.test[-1]
    train_timeline = _resolve_timeline(dataset, start=train_start, end=train_end)

    train_rows = []
    for cand in candidates:
        variant = cand.params['variant']
        horizon = int(cand.params['interval'])
        signal = DiagnosticSignal(
            name=variant,
            values=raw_factors_clipped[variant],
            source_stage='raw',
            factor_name=variant,
        )
        offsets = _generate_anchor_offsets(
            train_timeline, horizon, SELECTION_N_ANCHORS
        )
        anchor_sharpes = []
        for offset in offsets:
            spec = replace(
                ts_spec,
                start=train_start,
                end=train_end,
                rebalance=replace(
                    ts_spec.rebalance,
                    interval=horizon,
                    anchor=train_timeline[int(offset)],
                ),
            )
            anchor_sharpes.append(_run_sharpe(signal, spec))
        train_rows.append({
            'cid': cand.cid,
            'variant': variant,
            'horizon': horizon,
            'lookback': (
                float(VARIANT_LOOKBACK.loc[variant])
                if LOOKBACK_PARAM is not None else np.nan
            ),
            'anchor0_sharpe': anchor_sharpes[0],
            'train_score': float(np.mean(anchor_sharpes)),
            'train_std': (
                float(np.std(anchor_sharpes, ddof=1))
                if len(anchor_sharpes) > 1 else 0.0
            ),
            'n_anchors': len(anchor_sharpes),
        })

    train_table = pd.DataFrame(train_rows)
    rule_selection = {}

    # A：只看第 0 个相位，保持与旧规则可比。
    rule_selection['A'] = train_table.sort_values(
        ['anchor0_sharpe', 'cid'], ascending=[False, True]
    ).iloc[0]
    # C：均匀相位的平均 Sharpe；平手时偏好离散度更低者。
    rule_selection['C'] = train_table.sort_values(
        ['train_score', 'train_std', 'cid'], ascending=[False, True, True]
    ).iloc[0]
    # B：C 的分数，但候选集先按 lookback >= ratio * horizon 收缩。
    if 'B' in SELECTION_VARIANTS:
        pool_b = train_table.loc[
            train_table['lookback'] >= LOOKBACK_INTERVAL_RATIO * train_table['horizon']
        ]
        if pool_b.empty:
            raise ValueError('B 规则的候选集为空，请检查 lookback_interval_ratio。')
        rule_selection['B'] = pool_b.sort_values(
            ['train_score', 'train_std', 'cid'], ascending=[False, True, True]
        ).iloc[0]

    selections = []
    fold_weights = {}
    for variant_rule in SELECTION_VARIANTS:
        best = rule_selection[variant_rule]
        signal = DiagnosticSignal(
            name=best['variant'],
            values=raw_factors_clipped[best['variant']],
            source_stage='raw',
            factor_name=best['variant'],
        )
        test_spec = replace(
            ts_spec,
            start=test_start,
            end=test_end,
            rebalance=replace(
                ts_spec.rebalance,
                interval=int(best['horizon']),
                anchor=None,
            ),
        )
        test_result = DiagnosticPortfolioExperimentRunner(
            signal=signal, dataset=dataset, spec=test_spec
        ).run()
        weight_result = DiagnosticPortfolioExperimentRunner(
            signal=signal, dataset=dataset, spec=test_spec
        ).run_weight()
        weights = as_weight_series(weight_result.target_weights)
        timestamps = weights.index.get_level_values('timestamp')
        weights = weights.loc[
            (timestamps >= test_start) & (timestamps <= test_end)
        ]
        fold_weights[variant_rule] = weights
        selections.append({
            'fold': fold_index,
            'variant': variant_rule,
            'factor_variant': best['variant'],
            'horizon': int(best['horizon']),
            'lookback': float(best['lookback']),
            'selection_score': float(
                best['anchor0_sharpe'] if variant_rule == 'A' else best['train_score']
            ),
            'train_score': float(best['train_score']),
            'train_std': float(best['train_std']),
            'n_anchors': int(best['n_anchors']),
            'test_sharpe': float(
                test_result.performance.loc['proxy_net', 'sharpe']
            ),
            'satisfies_prior': (
                bool(best['lookback'] >= LOOKBACK_INTERVAL_RATIO * best['horizon'])
                if LOOKBACK_PARAM is not None else pd.NA
            ),
        })
    return {
        'fold': fold_index,
        'selections': selections,
        'weights': fold_weights,
    }


with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
    task_stream = Parallel(
        n_jobs=PROTOCAL['scan_n_jobs'],
        batch_size=1,
        return_as='generator',
    )(delayed(run_fold)(index, fold) for index, fold in enumerate(folds))
    fold_results = list(tqdm(task_stream, total=len(folds), disable=True))

fold_selection = pd.DataFrame([
    row for item in fold_results for row in item['selections']
])
weights_by_variant = {
    variant_rule: [item['weights'][variant_rule] for item in fold_results]
    for variant_rule in SELECTION_VARIANTS
}

selection_view = fold_selection.assign(
    pair=fold_selection['factor_variant'].astype(str)
    + ' / '
    + fold_selection['horizon'].astype(str)
).pivot(
    index='fold',
    columns='variant',
    values=['pair', 'test_sharpe'],
)
selection_view = selection_view[
    [(metric, variant_rule) for metric in ('pair', 'test_sharpe')
     for variant_rule in SELECTION_VARIANTS]
]
show_table(
    selection_view,
    '表 7.3  各规则的逐折选中参数（变体 / horizon）与测试 Sharpe',
    decimals=4,
    max_rows=25,
)

_summary_rows = []
for variant_rule in SELECTION_VARIANTS:
    sub = fold_selection.loc[fold_selection['variant'].eq(variant_rule)]
    row = {
        'variant': variant_rule,
        'n_folds': len(sub),
        'n_distinct_pairs': sub[['factor_variant', 'horizon']].drop_duplicates().shape[0],
        'mean_selection_score': sub['selection_score'].mean(),
        'mean_train_score': sub['train_score'].mean(),
        'mean_train_std': sub['train_std'].mean(),
        'mean_test_sharpe': sub['test_sharpe'].mean(),
        'median_test_sharpe': sub['test_sharpe'].median(),
    }
    if LOOKBACK_PARAM is not None:
        row['n_lookback_lt_horizon'] = int((sub['lookback'] < sub['horizon']).sum())
    _summary_rows.append(row)
selection_summary = pd.DataFrame(_summary_rows).set_index('variant')
show_table(selection_summary, '表 7.4  各选择规则的摘要', decimals=4)
""")


def cell_wf_accounting(cfg) -> str:
    return _md(r"""
# 把各规则逐折的目标权重分别拼成连续样本外权重，再统一记账。
from factors.diagnostic_portfolio.experiment import compute_accounting_artifacts

global_timeline = build_global_timeline(dataset.main_panel)
weights_series = {}
wf_artifacts = {}
for variant_rule in SELECTION_VARIANTS:
    weights = pd.concat(weights_by_variant[variant_rule]).sort_index()
    assert weights.index.is_unique and weights.index.is_monotonic_increasing
    weights_wide = weights.unstack()
    timeline_truncated = global_timeline[
        global_timeline.slice_indexer(
            start=weights_wide.index[0],
            end=weights_wide.index[-1],
        )
    ]
    assert weights_wide.index.equals(timeline_truncated)
    weights_series[variant_rule] = weights
    wf_artifacts[variant_rule] = compute_accounting_artifacts(
        cost=ts_spec.cost,
        signal_values=None,
        weights=weights,
        panel=dataset.main_panel['True_Return'].rename('true_return').to_frame(),
        timeline=None,
        missing_return_policy=PROTOCAL['missing_return_policy'],
        annualization_factor=PROTOCAL['annualization_factor'],
    )

wf_perf_frames = []
for variant_rule, facts in wf_artifacts.items():
    perf = facts.performance.loc[['gross', 'proxy_net']].copy()
    perf['variant'] = variant_rule
    wf_perf_frames.append(perf)
wf_perf_by_variant = (
    pd.concat(wf_perf_frames)
    .set_index('variant', append=True)
    .reorder_levels(['variant', 'return_type'])
)
show_table(wf_perf_by_variant, '表 7.5  Walk-forward 样本外绩效', decimals=4)

fixed_ret = ts_ref_result.portfolio_returns['proxy_net_return'].loc[
    str(fold_table['test_start'].min().year):
]
fixed_metrics = _period_metrics(fixed_ret)
benchmark_table = pd.DataFrame(
    [fixed_metrics],
    index=pd.Index(['fixed_TS（同期）'], name='variant'),
)
show_table(benchmark_table, '表 7.6  同期固定参考 TS（非 walk-forward）', decimals=4)

fig, axes = plt.subplots(1, 3, figsize=(16, 4))
_palette = ['#4c72b0', '#dd8452', '#55a868', '#c44e52']
_colors = {
    variant_rule: _palette[index % len(_palette)]
    for index, variant_rule in enumerate(SELECTION_VARIANTS)
}
for variant_rule in SELECTION_VARIANTS:
    nav = wf_artifacts[variant_rule].nav['proxy_net_nav']
    nav.plot(ax=axes[0], label=variant_rule, color=_colors[variant_rule])
    drawdown = nav / nav.cummax() - 1.0
    drawdown.plot(ax=axes[1], label=variant_rule, color=_colors[variant_rule])
    axes[1].fill_between(drawdown.index, drawdown.values, 0,
                         color=_colors[variant_rule], alpha=0.12)

fixed_nav = ts_ref_result.nav['proxy_net_nav'].loc[
    str(fold_table['test_start'].min().year):
]
fixed_nav = fixed_nav / fixed_nav.iloc[0]
fixed_nav.plot(ax=axes[0], label='fixed TS（同期）', color='black',
               linestyle='--', linewidth=1.0)
axes[0].set_title('Walk-forward：proxy_net NAV')
axes[0].legend()
axes[1].set_title('Walk-forward：proxy_net 回撤')
axes[1].legend()

test_view = fold_selection.pivot(
    index='fold', columns='variant', values='test_sharpe'
)[list(SELECTION_VARIANTS)]
test_view.plot(
    kind='bar', ax=axes[2],
    color=[_colors[variant_rule] for variant_rule in SELECTION_VARIANTS],
)
axes[2].axhline(0, color='black', linewidth=0.8)
axes[2].set_title('各测试年的样本外 Sharpe')
axes[2].set_xlabel('fold')
axes[2].set_ylabel('Sharpe')
show_fig(fig, dpi=PROTOCAL['presentation']['figure_dpi'])

_lines = [
    f'{variant_rule} {wf_perf_by_variant.loc[(variant_rule, "proxy_net"), "sharpe"]:.3f}'
    for variant_rule in SELECTION_VARIANTS
]
display(Markdown(
    f'Walk-forward 样本外（{fold_table["test_start"].min().year}–'
    f'{fold_table["test_end"].max().year}）proxy_net Sharpe：'
    + '、'.join(_lines)
    + f'；同期固定参考 TS {fixed_metrics["sharpe"]:.3f}。'
    + (
        f' C 相对 A 的 Sharpe 差 '
        f'{wf_perf_by_variant.loc[("C", "proxy_net"), "sharpe"] - wf_perf_by_variant.loc[("A", "proxy_net"), "sharpe"]:+.3f}。'
        if 'C' in SELECTION_VARIANTS and 'A' in SELECTION_VARIANTS else ''
    )
    + (
        f' B 相对 C 的差 '
        f'{wf_perf_by_variant.loc[("B", "proxy_net"), "sharpe"] - wf_perf_by_variant.loc[("C", "proxy_net"), "sharpe"]:+.3f}；'
        f'B 的 {len(folds)} 个 fold 中仍有 '
        f'{selection_summary.loc["B", "n_lookback_lt_horizon"]} 个不满足 lookback>=horizon。'
        if 'B' in SELECTION_VARIANTS else ''
    )
    + ' 如果 C 没有优于 A，说明单 anchor 不是主要问题；如果 B 没有优于 C，'
      '说明时间尺度先验没有得到样本外支持。两种结果都要如实写。'
))
""")


def cell_section8(cfg) -> str:
    return _md("""
## 8．结论、边界与验收

下面不是预写结论，而是从本次实际运行的变量中自动生成的有限结论。它只适用于本文件
冻结的协议、数据截止日和开发期历史；不能修复此前的探索性选择偏差，也不构成实盘建议。
""")


def cell_conclusions(cfg) -> str:
    p = cfg['protocol']
    has_targets = bool(p['complementarity_targets'])
    return _md(r"""
_conclusions = ['### 基于本次实际结果的有限结论', '']

_n_products = dataset.main_panel.index.get_level_values('product').nunique()
_conclusions.append(
    f'- **样本**：{len(products_request)} 个请求品种、{_n_products} 个进入主面板；'
    f'研究期 {PROTOCAL["research_start"]} 至 {PROTOCAL["end_date"]}；'
    f'参考变体 `{ref_key}` 联合覆盖率 {overall.loc["joint_coverage", "值"]:.1%}。'
)
_conclusions.append(
    f'- **IC**：CS 的 IC 均值 {ic_table.loc[("CS", "IC"), "mean"]:.4f}'
    f'（NW p={ic_table.loc[("CS", "IC"), "nw_p"]:.3f}），'
    f'RankIC 均值 {ic_table.loc[("CS", "RankIC"), "mean"]:.4f}；'
    f'TS 的分品种 IC 均值 {ic_table.loc[("TS", "IC"), "mean"]:.4f}，'
    f'正 IC 品种占比 {ic_table.loc[("TS", "IC"), "positive_ratio"]:.1%}。'
)
_reg_lines = []
for _label, _ in _CONTROL_BLOCK_SPECS:
    _cs = reg_table.loc[('CS', _label, 'CS 截面均值')]
    _ts = reg_table.loc[('TS', _label, 'TS pooled：product FE')]
    _reg_lines.append(
        f'{_label}（CS p={_cs["p"]:.3f}，TS product-FE t={_ts["t"]:.2f}）'
    )
_conclusions.append('- **回归**：' + '；'.join(_reg_lines) + '。')
_conclusions.append(
    f'- **衰减**：CS 的 ICIR 峰值在 {decay_df["cs_icir"].idxmax()} 日'
    f'（{decay_df["cs_icir"].max():.4f}），主期限 {PROTOCAL["primary_horizon"]} 日为 '
    f'{decay_df.loc[PROTOCAL["primary_horizon"], "cs_icir"]:.4f}；'
    f'TS 的分品种 IC 均值峰值在 {decay_df["ts_mean_ic"].idxmax()} 日。'
)
_conclusions.append(
    f'- **组合**：CS proxy_net Sharpe {perf_table.loc[("CS", "proxy_net"), "sharpe"]:.3f}、'
    f'CAGR {perf_table.loc[("CS", "proxy_net"), "cagr"]:.2%}、'
    f'最大回撤 {perf_table.loc[("CS", "proxy_net"), "max_drawdown"]:.2%}；'
    f'TS 分别为 {perf_table.loc[("TS", "proxy_net"), "sharpe"]:.3f}、'
    f'{perf_table.loc[("TS", "proxy_net"), "cagr"]:.2%}、'
    f'{perf_table.loc[("TS", "proxy_net"), "max_drawdown"]:.2%}。'
)
_first_period = f'{PROTOCAL["performance_periods"][0][0]}-{PROTOCAL["performance_periods"][0][1]}'
_last_period = f'{PROTOCAL["performance_periods"][-1][0]}-{PROTOCAL["performance_periods"][-1][1]}'
_conclusions.append(
    f'- **分时期**：TS 的 proxy_net Sharpe 从 {_first_period} 的 '
    f'{period_table.loc[("TS", _first_period), "sharpe"]:.3f} 变为 {_last_period} 的 '
    f'{period_table.loc[("TS", _last_period), "sharpe"]:.3f}；'
    f'CS 同期分别为 {period_table.loc[("CS", _first_period), "sharpe"]:.3f} 和 '
    f'{period_table.loc[("CS", _last_period), "sharpe"]:.3f}。'
    '这是“因子衰减”的组合层证据，不能只用全样本 Sharpe 概括。'
)
_conclusions.append(
    f'- **成本**：CS 平均换手 {turnover_table.loc["CS", "mean_turnover"]:.3f}、'
    f'单位敞口交易强度 {turnover_table.loc["CS", "turnover_per_gross"]:.3f}、'
    f'3 bp 年化拖累约 {turnover_table.loc["CS", "cost_drag_3bp"]:.2%}；'
    f'TS 分别为 {turnover_table.loc["TS", "mean_turnover"]:.3f}、'
    f'{turnover_table.loc["TS", "turnover_per_gross"]:.3f}、'
    f'{turnover_table.loc["TS", "cost_drag_3bp"]:.2%}。'
    '未建模滑点、移仓换月和品种间费率差异，真实成本会更高。'
)
_conclusions.append(
    f'- **调仓相位**：CS 的 Sharpe 极差 {anchor_table.loc["CS", "range"]:.3f}，'
    f'TS 为 {anchor_table.loc["TS", "range"]:.3f}。'
    '相位敏感性是研究结论的一部分；实盘调仓日不能按回测最优相位挑。'
)
_conclusions.append(
    f'- **归因**：CS 盈利最多三年 {extreme_years["CS"]["盈利前3年"]}，'
    f'亏损最多三年 {extreme_years["CS"]["亏损前3年"]}；'
    f'TS 分别为 {extreme_years["TS"]["盈利前3年"]} 和 {extreme_years["TS"]["亏损前3年"]}。'
    '若收益集中在少数年份或单一板块，应视为集中度风险。'
)
if PROTOCAL['complementarity_targets']:
    _comp_lines = []
    for _profile in ('CS', 'TS'):
        for _name in PROTOCAL['complementarity_targets']:
            _comp_lines.append(
                f'{_profile} vs {_name} '
                f'{complementarity_table.loc[(_profile, _name), "return_corr"]:.3f}'
            )
    _conclusions.append(
        '- **互补性**：`return_corr` 分别为 ' + '、'.join(_comp_lines)
        + '。低相关不等于合成有增益。'
    )
else:
    _conclusions.append(
        '- **互补性**：按协议不设参照因子，本节不适用；本因子只报告单独的预测与组合证据。'
    )
_conclusions.append(
    f'- **参数扫描**：CS 样本内最优 `{best_scan_table.loc[("CS", "最优"), "variant"]}`、'
    f'horizon={best_scan_table.loc[("CS", "最优"), "horizon"]}，Sharpe '
    f'{best_scan_table.loc[("CS", "最优"), "sharpe_mean"]:.3f}，参考参数 '
    f'{best_scan_table.loc[("CS", "参考"), "sharpe_mean"]:.3f}；'
    f'TS 最优 `{best_scan_table.loc[("TS", "最优"), "variant"]}`、'
    f'horizon={best_scan_table.loc[("TS", "最优"), "horizon"]}，Sharpe '
    f'{best_scan_table.loc[("TS", "最优"), "sharpe_mean"]:.3f}，参考参数 '
    f'{best_scan_table.loc[("TS", "参考"), "sharpe_mean"]:.3f}。'
)
_wf_lines = [
    f'{variant_rule} {wf_perf_by_variant.loc[(variant_rule, "proxy_net"), "sharpe"]:.3f}'
    f'/{wf_perf_by_variant.loc[(variant_rule, "proxy_net"), "cagr"]:.2%}'
    f'/{wf_perf_by_variant.loc[(variant_rule, "proxy_net"), "max_drawdown"]:.2%}'
    for variant_rule in SELECTION_VARIANTS
]
_conclusions.append(
    f'- **Walk-forward 选择规则**（Sharpe/CAGR/最大回撤）：' + '；'.join(_wf_lines)
    + f'；同期固定参考 TS Sharpe {fixed_metrics["sharpe"]:.3f}。'
)
if 'B' in SELECTION_VARIANTS:
    _conclusions.append(
        f'- **选择规则对照**：C 相对 A 的 Sharpe 差 '
        f'{wf_perf_by_variant.loc[("C", "proxy_net"), "sharpe"] - wf_perf_by_variant.loc[("A", "proxy_net"), "sharpe"]:+.3f}；'
        f'B 相对 C 的差 {wf_perf_by_variant.loc[("B", "proxy_net"), "sharpe"] - wf_perf_by_variant.loc[("C", "proxy_net"), "sharpe"]:+.3f}；'
        f'B 仍有 {selection_summary.loc["B", "n_lookback_lt_horizon"]} 个 fold 不满足先验。'
    )
else:
    _conclusions.append(
        '- **选择规则对照**：本因子没有形成窗口参数，协议只启用 A/C；'
        f'C 相对 A 的 Sharpe 差 '
        f'{wf_perf_by_variant.loc[("C", "proxy_net"), "sharpe"] - wf_perf_by_variant.loc[("A", "proxy_net"), "sharpe"]:+.3f}。'
    )
_conclusions.extend([
    '',
    '**边界**：本 notebook 没有建模真实成交、涨跌停无法成交、容量冲击、精确手续费、'
    '整数手数和保证金；成本是单一费率的线性换手代理，换月成本未单独计入；'
    '板块分类使用当前静态标签，不声称拥有历史分类版本。',
    '**解释纪律**：置信区间跨零时写“证据不足”，不写“因子无效”；样本外低于样本内时'
    '写“选择偏差”，不通过改截止日、翻转方向或扩展候选来修复。',
])
display(Markdown('\n'.join(_conclusions)))

acceptance = pd.Series({
    '协议版本': PROTOCAL['version'],
    '协议 ID': PROTOCAL['protocol_id'],
    '协议哈希': PROTOCOL_HASH,
    '数据截止': PROTOCAL['end_date'],
    '研究期起点': PROTOCAL['research_start'],
    '请求品种数': len(products_request),
    '主面板品种数': _n_products,
    '因子变体数': len(raw_factors),
    'Walk-forward 折数': len(folds),
    'Walk-forward 变体数': len(SELECTION_VARIANTS),
    'Walk-forward 训练 anchor 数': SELECTION_N_ANCHORS,
    '样本外起点': str(fold_table['test_start'].min()),
    '样本外终点': str(fold_table['test_end'].max()),
    '运行时长（秒）': round(time.perf_counter() - STARTED, 1),
})
show_table(acceptance.to_frame('值'), '表 8.1  验收清单', decimals=None)
""")


def cell_appendix(cfg) -> str:
    p = cfg['protocol']
    n_scan = 1
    for values in p['factor_parameter_space'].values():
        n_scan *= len(values)
    n_scan *= len(p['horizons'])
    return _md(f"""
## 附录

### A．完整参数扫描表

正文只展示最优参数与热力图；下面是全部 {n_scan} 组 `(mode, variant, horizon)` 的
完整结果，供复核。`sharpe_std` 是均匀相位之间的离散度，不是时间序列标准误。

### B．复现说明

- 运行环境：Conda `base`，Python 3.12；从仓库根目录启动 Jupyter，执行“重启内核并运行全部”。
- 数据：`db/market/daily_snapshots`、`db/derived/master_tables`、`db/rules`；数据截止 `{p['end_date']}`。
- 本 notebook 的图表全部由文件内代码生成；没有外部图片或手工粘贴的结果。
- 参数扫描与 walk-forward 使用 joblib 多进程；Windows 下为 spawn，首次运行会重复导入模块，属正常现象。
- 协议哈希 `{p['protocol_id']}` 由 §1 的 `PROTOCOL_HASH` 给出；把本文件与同目录其它几份
  单因子 notebook 放在一起阅读时，先核对协议卡与哈希。
""")


def cell_appendix_table(cfg) -> str:
    return _md(r"""
scan_full = scan_df.reset_index().join(
    variant_meta.set_index('variant_key'), on='variant'
).sort_values(['mode', 'variant', 'horizon'])
show_table(scan_full, f'表 A.1  完整参数扫描结果（{len(scan_full)} 组）',
           decimals=4, max_rows=80)
""")


# ============================================================
# 组装 notebook
# ============================================================


def _ic_note_cell(cfg) -> str:
    """IC 汇总 cell：沿用模板实现，只把表题里的“主期限 5 日”改成协议口径。"""
    template = nbformat.read(TEMPLATE, as_version=4)
    source = template.cells[15].source
    return source.replace(
        "'表 4.1  IC 与 RankIC 汇总（主期限 5 日）'",
        "f'表 4.1  IC 与 RankIC 汇总（主期限 {PROTOCAL[\"primary_horizon\"]} 日）'",
    )


def _decay_note_cell(cfg) -> str:
    """衰减 cell：沿用模板实现，只把写死的“主期限 5 日”改成协议口径。"""
    template = nbformat.read(TEMPLATE, as_version=4)
    source = template.cells[19].source
    source = source.replace(
        '主期限 5 日的 ICIR', '主期限 {PROTOCAL["primary_horizon"]} 日的 ICIR'
    )
    source = source.replace(
        'decay_df.loc[5, "cs_icir"]',
        'decay_df.loc[PROTOCAL["primary_horizon"], "cs_icir"]',
    )
    return source


#: 需要替换或删除的模板 cell 索引 → 生成函数（None 表示删除）。
REPLACEMENTS = {
    0: cell_title,
    1: cell_problem,
    4: cell_section1,
    5: lambda cfg: _md(protocol_source(cfg['protocol'])),
    6: cell_protocol_table,
    8: cell_data,
    10: cell_section3,
    11: cell_factor_build,
    12: cell_factor_summary,
    13: cell_section4,
    15: _ic_note_cell,
    16: cell_section42,
    17: cell_regression,
    19: _decay_note_cell,
    20: cell_section5_intro,
    23: cell_performance,
    24: cell_section52,
    25: cell_turnover,
    27: cell_anchor,
    29: None,  # 归因 cell 在下面单独处理（保留模板实现，仅替换结尾解读）
    30: cell_section6,
    31: cell_complementarity,
    33: cell_section71,
    34: cell_scan,
    35: cell_section72,
    37: cell_walk_forward,
    38: cell_wf_accounting,
    39: cell_section8,
    40: cell_conclusions,
    41: cell_appendix,
    42: cell_appendix_table,
}


def _attribution_cell(cfg) -> str:
    """归因 cell：沿用模板实现，只把结尾与空仓期相关的解读改成通用口径。"""
    template = nbformat.read(TEMPLATE, as_version=4)
    source = template.cells[29].source
    marker = "display(Markdown(\n    f'CS 的正贡献年份"
    head = source.split(marker)[0]
    tail = r"""display(Markdown(
    f'CS 的正贡献年份为 {yearly_table["CS"].drop(labels="合计", errors="ignore").nlargest(_top_n).index.tolist()}，'
    f'负贡献年份为 {yearly_table["CS"].drop(labels="合计", errors="ignore").nsmallest(_top_n).index.tolist()}；'
    f'TS 分别为 {yearly_table["TS"].drop(labels="合计", errors="ignore").nlargest(_top_n).index.tolist()} 和 '
    f'{yearly_table["TS"].drop(labels="合计", errors="ignore").nsmallest(_top_n).index.tolist()}。'
    '如果全样本贡献集中在单一板块，或少数年份贡献了大部分收益，应把它写成“集中度风险”，'
    '而不是“稳定 alpha”。若某个 profile 在样本前段因截面品种数不足而空仓，对应年份的'
    '贡献接近 0，这是约束生效，不是因子失效。'
))
"""
    return head + tail


def _apply_smoke(protocol: dict) -> dict:
    """把协议压缩到最小可执行规模，只用于冒烟验证。"""
    p = deepcopy(protocol)
    p['horizons'] = [5]
    p['decay_max_horizon'] = 5
    p['decay_report_horizons'] = [1, 5]
    # 主期限必须落在标签可构造的窗口内，否则 primary_label 会缺列。
    p['primary_horizon'] = min(int(p['primary_horizon']), 5)
    p['walk_forward']['embargo'] = p['primary_horizon']
    p['scan_n_anchors'] = 2
    p['anchor_n_anchors'] = 2
    p['walk_forward']['selection_n_anchors'] = 2
    p['performance_periods'] = [(int(p['research_start'][:4]), int(p['end_date'][:4]))]
    return p


def build(cfg, output_path: Path, smoke: bool = False) -> Path:
    template = nbformat.read(TEMPLATE, as_version=4)
    cfg = deepcopy(cfg)
    if smoke:
        cfg['protocol'] = _apply_smoke(cfg['protocol'])
        cfg['protocol_id'] = cfg['protocol_id'] + '-smoke'

    # protocol_id 属于协议本体：注入到 version 之后，保证协议表与源码一致。
    _protocol = cfg['protocol']
    cfg['protocol'] = {
        'version': _protocol['version'],
        'protocol_id': cfg['protocol_id'],
        **{key: value for key, value in _protocol.items() if key != 'version'},
    }

    cells = []
    for index, template_cell in enumerate(template.cells):
        if index == 31 and not cfg['protocol']['complementarity_targets']:
            # 按协议不设参照因子时，第 6 节只保留说明，不生成分析代码。
            continue
        if index in REPLACEMENTS:
            builder = REPLACEMENTS[index]
            if builder is None:
                source = _attribution_cell(cfg)
            else:
                source = builder(cfg)
            if source is None:
                continue
            cell = deepcopy(template_cell)
            cell.source = source
        else:
            cell = deepcopy(template_cell)
            cell.source = cell.source
        if cell.cell_type == 'code':
            cell.outputs = []
            cell.execution_count = None
        cells.append(cell)

    notebook = nbformat.v4.new_notebook(
        cells=cells,
        metadata=template.metadata,
    )
    notebook.metadata['kernelspec'] = template.metadata.get('kernelspec', {})
    output_path.parent.mkdir(parents=True, exist_ok=True)
    nbformat.write(notebook, output_path)
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--smoke', action='store_true', help='生成冒烟用的小规模 notebook')
    parser.add_argument('--only', default=None, help='只生成指定名字的 notebook')
    args = parser.parse_args()

    for name, cfg in CONFIGS.items():
        if args.only and name != args.only:
            continue
        target_dir = SMOKE_DIR if args.smoke else OUTPUT_DIR
        path = build(cfg, target_dir / f"{cfg['name']}.ipynb", smoke=args.smoke)
        print(f'已生成：{path.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
