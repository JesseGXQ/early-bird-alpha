"""生成 README 的数据资产统计、表格片段与三张数据图。

只读取仓库内的 ``db/``，产物写入 ``docs/readme/``：

    docs/readme/assets/   三张数据图 + logo
    docs/readme/tables/   README 中三张表格的 markdown 原文
    docs/readme/stats.json

用法（仓库根目录、Conda base）：::

    python docs/readme/build_data_figures.py
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
import sys
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd
from PIL import Image

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ASSETS = HERE / 'assets'
TABLES = HERE / 'tables'
ASSETS.mkdir(parents=True, exist_ok=True)
TABLES.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(HERE))
from plot_style import apply_style, style_axes, PALETTE  # noqa: E402

os.chdir(REPO)
sys.path.insert(0, str(REPO))

from data.facade import DataFacade  # noqa: E402

PRODUCTS = ['CU', 'RB', 'I', 'M', 'SR', 'MA', 'AU', 'IF']


# ---------------------------------------------------------------- 1. 主连面板
def build_panel(facade: DataFacade) -> None:
    panel = facade.get_historical_vector_multiple_products(
        PRODUCTS,
        start_date=dt.date(2020, 1, 2),
        end_date=dt.date(2024, 12, 31),
    )
    if 'trading_date' in panel.columns:
        panel = panel.drop(columns=['trading_date'])
    wide = panel['Adj_Close'].unstack('product')[PRODUCTS].dropna(how='all')
    wide = wide / wide.apply(lambda s: s.dropna().iloc[0]) * 100

    fig, ax = plt.subplots(figsize=(12, 5.4))
    for idx, product in enumerate(PRODUCTS):
        series = wide[product].dropna()
        ax.plot(series.index, series.values, color=PALETTE[idx], lw=1.5,
                label=product, solid_capstyle='round')
        ax.annotate(product, (series.index[-1], series.values[-1]),
                    xytext=(6, 0), textcoords='offset points', va='center',
                    fontsize=9.5, color=PALETTE[idx], fontweight='semibold')
    ax.axhline(100, color='#cfcfcf', lw=0.8, zorder=0)
    ax.set_xlim(wide.index[0], wide.index[-1] + pd.Timedelta(days=210))
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y'))
    ax.xaxis.set_major_locator(mdates.YearLocator())
    ax.set_ylabel('归一化价格（起点 = 100）')
    style_axes(ax, '后复权主力连续合约 · 八个品种')
    ax.margins(x=0)
    fig.tight_layout()
    fig.savefig(ASSETS / 'data_panel_prices.png', dpi=200)
    plt.close(fig)

    subset = (
        panel.reset_index()
        .query("trading_date == '2024-06-03'")
        .sort_values('product')
        [['product', 'Dominant_Contract', 'Adj_Close',
          'Volume', 'OpenInterest', 'True_Return']]
    )
    subset['Adj_Close'] = subset['Adj_Close'].map(lambda v: f'{v:,.0f}')
    subset['Volume'] = subset['Volume'].map(lambda v: f'{v:,.0f}')
    subset['OpenInterest'] = subset['OpenInterest'].map(lambda v: f'{v:,.0f}')
    subset['True_Return'] = subset['True_Return'].map(
        lambda v: '—' if pd.isna(v) else f'{v:+.4f}')
    (TABLES / 'panel.md').write_text(
        subset.to_markdown(index=False), encoding='utf-8')


# ---------------------------------------------------------------- 2. 期限结构
def build_term_structure(facade: DataFacade) -> None:
    ts = facade.get_term_structure_data(
        'CU', start_date=dt.date(2019, 1, 1), end_date=dt.date(2025, 6, 30))
    ts = ts.reset_index()
    ts['trading_date'] = pd.to_datetime(ts['trading_date'])
    ts['last_trade_date'] = pd.to_datetime(ts['last_trade_date'], errors='coerce')
    ts['days_to_expiry'] = (ts['last_trade_date'] - ts['trading_date']).dt.days
    ts['months_to_expiry'] = ts['days_to_expiry'] / 30.4375

    sample_dates = ['2020-01-06', '2022-06-01', '2024-06-03']
    fig, ax = plt.subplots(figsize=(11, 5))
    for idx, day in enumerate(sample_dates):
        curve = (
            ts[ts['trading_date'] == pd.Timestamp(day)]
            .sort_values('months_to_expiry')
        )
        relative = (curve['Close'] / curve['Close'].iloc[0] - 1) * 100
        ax.plot(curve['months_to_expiry'], relative,
                marker='o', ms=3.5, lw=1.8,
                color=PALETTE[idx], label=f'{day} 收盘')
        ax.annotate(f'{relative.iloc[-1]:+.1f}%',
                    (curve['months_to_expiry'].iloc[-1], relative.iloc[-1]),
                    xytext=(8, 0), textcoords='offset points',
                    va='center', fontsize=9, color=PALETTE[idx])
    ax.axhline(0, color='#cfcfcf', lw=0.9, zorder=0)
    ax.set_xlabel('距最后交易日（月）')
    ax.set_ylabel('相对近月价格（%）')
    ax.set_xlim(0, 12.6)
    ax.legend(loc='lower left', ncol=3)
    style_axes(ax, '同一品种、不同年份的期限结构曲线（CU）')
    fig.tight_layout()
    fig.savefig(ASSETS / 'data_term_structure.png', dpi=200)
    plt.close(fig)

    one_day = (
        ts[(ts['trading_date'] == pd.Timestamp('2024-06-03'))]
        .sort_values('months_to_expiry')
        [['contract', 'Close', 'is_dominant', 'OpenInterest', 'Volume',
          'months_to_expiry', 'last_trade_date']]
        .head(6)
    )
    one_day['months_to_expiry'] = one_day['months_to_expiry'].round(1)
    one_day['Close'] = one_day['Close'].map(lambda v: f'{v:,.0f}')
    one_day['OpenInterest'] = one_day['OpenInterest'].map(lambda v: f'{v:,.0f}')
    one_day['Volume'] = one_day['Volume'].map(lambda v: f'{v:,.0f}')
    one_day['last_trade_date'] = one_day['last_trade_date'].dt.strftime('%Y-%m-%d')
    one_day = one_day.rename(columns={
        'contract': '合约', 'Close': '收盘价', 'is_dominant': '主力',
        'OpenInterest': '持仓量', 'Volume': '成交量',
        'months_to_expiry': '剩余月数', 'last_trade_date': '最后交易日',
    })
    one_day['主力'] = one_day['主力'].map(lambda v: '●' if v else '')
    (TABLES / 'term_structure.md').write_text(
        one_day.to_markdown(index=False), encoding='utf-8')


# ---------------------------------------------------------------- 3. 仓单
def build_receipts(facade: DataFacade) -> None:
    receipts = facade.get_warehouse_receipt_data(
        'CU', start_date=dt.date(2019, 1, 1), end_date=dt.date(2024, 12, 31),
        aggregate=True)
    receipts = receipts.set_index('trading_date')['receipt_quantity'].astype('float64')
    price = facade.get_historical_vector(
        'CU', start_date=dt.date(2019, 1, 1), end_date=dt.date(2024, 12, 31),
    )['Raw_Close']

    fig, ax = plt.subplots(figsize=(11.5, 4.8))
    monthly = receipts.resample('M').last()
    ax.fill_between(monthly.index, monthly.values / 1e4, color='#c9d6e4',
                    alpha=0.85, linewidth=0, label='仓单（万吨，左轴）', zorder=1)
    ax.plot(monthly.index, monthly.values / 1e4, color='#7f9bb8', lw=1.0,
            zorder=2)
    ax.set_ylabel('仓单（万吨）')
    ax2 = ax.twinx()
    ax2.plot(price.index, price.values, color='#b4543f', lw=1.4,
             label='CU 主力收盘价（右轴）', zorder=3)
    ax2.set_ylabel('价格（元 / 吨）')
    ax2.grid(False)
    ax2.spines['top'].set_visible(False)
    ax2.spines['right'].set_visible(True)
    ax2.spines['right'].set_color('#d0d0d0')
    ax.xaxis.set_major_formatter(mdates.DateFormatter('%Y'))
    ax.set_xlim(receipts.index[0], receipts.index[-1])
    style_axes(ax, '交易所仓单 vs 主力价格（CU）')
    handles, labels = ax.get_legend_handles_labels()
    handles2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(handles + handles2, labels + labels2, loc='upper left', ncol=2)
    fig.tight_layout()
    fig.savefig(ASSETS / 'data_receipts.png', dpi=200)
    plt.close(fig)

    table = facade.get_warehouse_receipt_data(
        'CU', start_date=dt.date(2024, 6, 3), end_date=dt.date(2024, 6, 5),
        aggregate=True)
    table = table[['trading_date', 'receipt_quantity',
                   'receipt_change_quantity', 'unit']].copy()
    table['trading_date'] = table['trading_date'].dt.strftime('%Y-%m-%d')
    table['receipt_quantity'] = table['receipt_quantity'].map(lambda v: f'{v:,.0f}')
    table['receipt_change_quantity'] = table['receipt_change_quantity'].map(
        lambda v: f'{v:+,.0f}')
    table = table.rename(columns={
        'trading_date': '交易日', 'receipt_quantity': '仓单量',
        'receipt_change_quantity': '日变化', 'unit': '单位'})
    (TABLES / 'receipts.md').write_text(
        table.to_markdown(index=False), encoding='utf-8')


# ---------------------------------------------------------------- 4. 数据资产
def collect_stats() -> dict:
    files = sorted(glob.glob(
        r'db\market\daily_snapshots\bar_1d\bar_1d_tushare\cleaned\*.parquet'))
    products, dates, contracts = set(), set(), set()
    rows = 0
    for path in files:
        frame = pd.read_parquet(path, columns=['instrument', 'date', 'product'])
        products.update(frame['product'].unique())
        contracts.update(frame['instrument'].unique())
        dates.update(frame['date'].unique())
        rows += len(frame)

    wr_files = sorted(glob.glob('db/fundamental/warehouse_receipts/*.parquet'))
    wr_rows, wr_min, wr_max = 0, None, None
    for path in wr_files:
        frame = pd.read_parquet(path, columns=['trading_date'])
        wr_rows += len(frame)
        if frame['trading_date'].notna().any():
            lo, hi = frame['trading_date'].min(), frame['trading_date'].max()
            wr_min = lo if wr_min is None else min(wr_min, lo)
            wr_max = hi if wr_max is None else max(wr_max, hi)

    stats = {
        'snapshot_rows': rows,
        'snapshot_files': len(files),
        'products': len(products),
        'contracts': len(contracts),
        'trading_days': len(dates),
        'first_date': str(min(dates))[:10],
        'last_date': str(max(dates))[:10],
        'exchanges': ['CFFEX', 'CZCE', 'DCE', 'GFEX', 'INE', 'SHFE'],
        'warehouse_rows': wr_rows,
        'warehouse_products': len(wr_files),
        'warehouse_first': str(wr_min)[:10],
        'warehouse_last': str(wr_max)[:10],
        'product_meta': len(glob.glob('db/rules/product_meta/*.yaml')),
        'registry_rows': sum(
            len(pd.read_parquet(p)) for p in
            glob.glob('db/rules/instrument_registry/*.parquet')),
        'daily_status_rows': sum(
            len(pd.read_parquet(p)) for p in
            glob.glob('db/rules/instrument_daily_status/*.parquet')),
        'master_tables': len(glob.glob('db/derived/master_tables/*.parquet')),
        'rollover_calendars': len(
            glob.glob('db/derived/master_tables/rollover_calendar/*.csv')),
    }
    (HERE / 'stats.json').write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding='utf-8')
    return stats


def build_logo() -> None:
    """把仓库根目录的 logo 缩到适合 README 的尺寸，避免提交 900 KB 原图。"""
    image = Image.open(REPO / 'logo_2.png').convert('RGBA')
    width = 320
    height = round(image.height * width / image.width)
    image.resize((width, height), Image.LANCZOS).save(
        ASSETS / 'logo_2.png', optimize=True)


def main() -> None:
    apply_style()
    build_logo()
    facade = DataFacade()
    build_panel(facade)
    build_term_structure(facade)
    build_receipts(facade)
    stats = collect_stats()
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f'\n图片已写入：{ASSETS}')
    print(f'表格已写入：{TABLES}')


if __name__ == '__main__':
    main()
