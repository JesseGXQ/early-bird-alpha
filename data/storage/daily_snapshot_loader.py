"""读取按品种或交易所、月份保存的日频快照。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
import pyarrow.dataset as ds

if TYPE_CHECKING:
    from data.rules.product_meta_manager import ProductMetaManager


class DailySnapshotLoader:
    """按品种读取快照，兼容旧文件和 ``EXCHANGE_YYYYMM.parquet`` 月度分区。

    品种所属交易所统一通过 ProductMetaManager 查询。
    """

    def __init__(self, daily_snapshot_dir: str, meta_manager: ProductMetaManager):
        self.daily_snapshot_dir = Path(daily_snapshot_dir)
        self.meta_manager = meta_manager

    def load(self, product: str, columns: list[str] | None = None) -> pd.DataFrame:
        """加载品种全部历史；指定列时保持所请求的列顺序和既有空列语义。

        月度数据按 ``instrument, date`` 排序并返回 RangeIndex。
        月度文件与目标品种旧文件并存时拒绝读取，防止迁移中途读到残缺数据。
        """
        if (self.daily_snapshot_dir / '.migration_in_progress').exists():
            raise ValueError('【DailySnapshotLoader】快照迁移尚未完成，请重新运行更新脚本恢复。')
        product = product.upper()
        exchange = self.meta_manager.get_static_meta(product).exchange
        legacy = self.daily_snapshot_dir / f'{exchange}_{product}.parquet'
        pattern = re.compile(rf'^{re.escape(exchange)}_\d{{4}}(0[1-9]|1[0-2])\.parquet$')
        files = sorted(p for p in self.daily_snapshot_dir.glob(f'{exchange}_*.parquet')
                       if pattern.fullmatch(p.name))
        if not files:
            try:
                return pd.read_parquet(legacy, columns=columns)
            except FileNotFoundError as exc:
                raise FileNotFoundError(
                    f'【DailySnapshotLoader】未找到 {product} 的日频快照：{legacy}；'
                    f'或 {exchange}_YYYYMM.parquet 月度分区。'
                ) from exc
        if legacy.exists():
            raise ValueError(
                f'【DailySnapshotLoader】{product} 的旧文件与月度分区并存，'
                '请完成迁移后再读取。'
            )
        dataset = ds.dataset([str(p) for p in files], format='parquet')
        # 筛选列与排序列可不在用户的投影列中，内部读取后再移除。
        selected = None if columns is None else list(dict.fromkeys([*columns, 'instrument', 'date']))
        frame = dataset.to_table(columns=selected, filter=ds.field('product') == product).to_pandas()
        if frame.empty:
            raise FileNotFoundError(
                f'【DailySnapshotLoader】{self.daily_snapshot_dir} 的 {exchange} 月度分区'
                f'中未找到品种 {product}。'
            )
        frame = frame.sort_values(['instrument', 'date'], kind='stable').reset_index(drop=True)
        if columns == []:
            return pd.DataFrame()
        return frame if columns is None else frame.loc[:, columns]

# ===========================================
# inline test
# ===========================================
if __name__ == '__main__':
    from data.rules.product_meta_manager import ProductMetaManager
    meta_dir = 'db/rules/product_meta'
    meta_manager = ProductMetaManager(meta_dir)
    snapshot_dir = r'db\market\daily_snapshots\bar_1d\bar_1d_tushare\cleaned'
    loader = DailySnapshotLoader(daily_snapshot_dir=snapshot_dir, meta_manager=meta_manager)
    df = loader.load(product='AP')
    print(df.head().to_string())
    print(f'last trading date is {df['date'].iloc[-1]}')