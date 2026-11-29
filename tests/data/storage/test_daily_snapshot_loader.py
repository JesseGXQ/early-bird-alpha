"""月度快照读取的格式兼容与跨分区语义测试。"""
from types import SimpleNamespace
from pathlib import Path

import pandas as pd
import pytest

from data.storage.daily_snapshot_loader import DailySnapshotLoader
from data.storage.daily_snapshot_manager import DailySnapshotManager


class Meta:
    def get_static_meta(self, product):
        return SimpleNamespace(exchange='SHFE')


def frame():
    return pd.DataFrame({
        'instrument': ['RB2701', 'CU2701', 'RB2701', 'RB2601'],
        'date': pd.to_datetime(['2026-01-05', '2026-01-05', '2025-12-31', '2025-12-31']),
        'product': ['RB', 'CU', 'RB', 'RB'], 'exchange': ['SHFE'] * 4,
        'close': [3., 9., 2., 1.], 'upper_limit': [4., 10., 3., 2.],
        'lower_limit': [2., 8., 1., 0.],
    })


def write_months(path, source):
    for period, part in source.groupby(source['date'].dt.strftime('%Y%m')):
        part.to_parquet(path / f'SHFE_{period}.parquet', index=False)


def test_months_match_legacy_and_manager_queries(tmp_path):
    source = frame()
    expected = source.loc[source['product'].eq('RB')].sort_values(['instrument', 'date']).reset_index(drop=True)
    legacy = tmp_path / 'SHFE_RB.parquet'
    expected.to_parquet(legacy, index=False)
    loader = DailySnapshotLoader(str(tmp_path), Meta())
    pd.testing.assert_frame_equal(loader.load('rb'), expected)
    legacy.unlink()
    write_months(tmp_path, source)
    pd.testing.assert_frame_equal(loader.load('rb'), expected)
    registry = SimpleNamespace(get_instrument_registry=lambda _: SimpleNamespace(product='RB'))
    manager = DailySnapshotManager(loader, registry)
    assert manager.get_price_limits('RB2701', pd.Timestamp('2026-01-05').date()) == (4., 2.)
    assert manager.get_product_df('RB').columns[:2].tolist() == ['Datetime', 'Contract']


@pytest.mark.parametrize('columns', [['close'], ['date', 'instrument', 'close'], [], ['close', 'date']])
def test_projection_does_not_require_filter_column(tmp_path, columns):
    source = frame()
    write_months(tmp_path, source)
    loader = DailySnapshotLoader(str(tmp_path), Meta())
    result = loader.load('RB', columns=columns)
    expected = source.loc[source['product'].eq('RB')].sort_values(['instrument', 'date']).reset_index(drop=True)
    expected = pd.DataFrame() if columns == [] else expected.loc[:, columns]
    pd.testing.assert_frame_equal(result, expected)


def test_mixed_formats_and_incomplete_migration_are_rejected(tmp_path):
    source = frame()
    write_months(tmp_path, source)
    source.to_parquet(tmp_path / 'SHFE_RB.parquet', index=False)
    loader = DailySnapshotLoader(str(tmp_path), Meta())
    with pytest.raises(ValueError, match='并存'):
        loader.load('RB')
    (tmp_path / '.migration_in_progress').write_text('SHFE', encoding='utf-8')
    with pytest.raises(ValueError, match='迁移尚未完成'):
        loader.load('RB')


@pytest.mark.parametrize(('product', 'exchange'), [('SO', 'CZCE'), ('LI', 'GFEX')])
def test_new_products_use_product_meta(tmp_path, product, exchange):
    """新品种使用正式品种 YAML 确定交易所，不依赖额外目录文件。"""
    from data.rules.product_meta_manager import ProductMetaManager
    source = frame().iloc[:1].assign(
        instrument=f'{product}2706', product=product, exchange=exchange,
        date=pd.to_datetime(['2026-11-27']),
    )
    source.to_parquet(tmp_path / f'{exchange}_202611.parquet', index=False)
    meta = ProductMetaManager(str(Path(__file__).resolve().parents[3] / 'db/rules/product_meta'))
    result = DailySnapshotLoader(str(tmp_path), meta).load(product.lower())
    pd.testing.assert_frame_equal(result, source.reset_index(drop=True))

def test_missing_data_and_bad_column_are_visible(tmp_path):
    loader = DailySnapshotLoader(str(tmp_path), Meta())
    with pytest.raises(FileNotFoundError, match='未找到'):
        loader.load('RB')
    write_months(tmp_path, frame())
    with pytest.raises(FileNotFoundError, match='未找到品种 ZN'):
        loader.load('ZN')
    with pytest.raises(Exception, match='nonexistent'):
        loader.load('RB', ['nonexistent'])
