"""
迁移并增量更新 Tushare 日频快照。

运行准备
--------
使用 Conda base 环境（先执行 conda activate base），依赖仓库 environment.yml
中的 pandas、pyarrow、requests，不要求安装 tushare SDK。凭证从仓库内
db/rules_ingestion/supplements/API凭证.txt 读取；也可通过 --token 手动指定本次使用的凭证。
脚本按自身位置定位仓库；下方相对路径示例在仓库根目录执行，在其他目录运行时
请改用脚本的绝对路径。

默认行为
--------
不带参数时处理六家交易所：先恢复或完成旧布局迁移，再追加每个交易所已有最大
日期之后的行情，同时追加新合约注册资料。数据保存为
db/market/daily_snapshots/bar_1d/bar_1d_tushare/cleaned/{EXCHANGE}_{YYYYMM}.parquet。
正常更新仅改写涉及的月份，历史修订必须显式指定 --start-date。

结束日期按北京时间限制：18 点前最多取到前一日，18 点后允许请求当日；实际
请求日期由供应商交易日历决定。无 ft_limit 权限时保留已有涨跌停价，新增缺失
值保持为空，并在执行报告中说明。

使用示例
--------
# 更新全部交易所到默认结束日期
python scripts/update_daily_snapshots.py

# 手动指定本次使用的 API token，优先于默认凭证文件
python scripts/update_daily_snapshots.py --token YOUR_TUSHARE_TOKEN

# 只更新上期所，并限制结束日期
python scripts/update_daily_snapshots.py --exchange SHFE --end-date 2026-11-27

# 重新请求并修订指定历史区间，也可用于权限具备后回填涨跌停价
python scripts/update_daily_snapshots.py --exchange SHFE --start-date 2026-06-29 --end-date 2026-11-27

# 只迁移本地旧文件，不联网
python scripts/update_daily_snapshots.py --migrate-only

# 调低请求频率；默认间隔 0.6 秒，允许的最小间隔为 0.5 秒
python scripts/update_daily_snapshots.py --interval 1.0

# 使用本机一键 PowerShell 入口，自动调用 AGENTS.md 指定的 base Python
./scripts/update_daily_snapshots.ps1 --exchange SHFE

参数与恢复
----------
--token 指定本次使用的 Tushare API token；省略时读取默认凭证文件。
手动 token 不写回凭证文件，也不写入日志或报告；格式无效时明确报错。
--exchange 支持 all（默认）、CFFEX、CZCE、DCE、GFEX、INE、SHFE。
日期参数支持 YYYY-MM-DD 或 YYYYMMDD；--start-date 与 --end-date 均包含边界。
指定 --start-date 会重新请求该区间而非复用行情缓存，且不能跳过尚未入库的日期。
省略 --end-date 时，使用上述默认结束日期。完整参数可通过 --help 查看。

单日失败会停止该交易所后续日期的更新，其他交易所继续，整体退出码为非零。
修复原因后以相同参数重跑即可续跑；迁移备份、恢复清单、原始响应和逐次报告
保存在同级 raw/ 目录，其中报告位于 raw/summaries/monthly_update_*.json。
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import time

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
EXCHANGES = ['CFFEX', 'CZCE', 'DCE', 'GFEX', 'INE', 'SHFE']
FIELDS = ['ts_code', 'trade_date', 'pre_close', 'pre_settle', 'open', 'high', 'low',
          'close', 'settle', 'change1', 'change2', 'vol', 'amount', 'oi', 'oi_chg']
COLUMNS = ['instrument', 'date', 'exchange', 'product', *FIELDS[2:], 'upper_limit', 'lower_limit']
REGISTRY_COLUMNS = ['instrument', 'product', 'exchange', 'list_date', 'last_trade_date',
                    'delivery_year', 'delivery_month', 'end_deliv_date', 'exchange_inst', 'multiplier']
PLAIN = re.compile(r'^[A-Z]+[0-9]{3,4}$')


def log(message: str) -> None:
    """输出不含凭证的执行进度。"""
    print(message, flush=True)


def atomic_json(path: Path, payload: dict) -> None:
    """先写临时文件再替换，避免中断留下半个 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    if path.exists() and path.read_text(encoding='utf-8-sig') == content:
        return
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(content, encoding='utf-8')
    temporary.replace(path)


def atomic_parquet(path: Path, frame: pd.DataFrame) -> bool:
    """相同数据不重写；实际变更使用同目录原子替换。"""
    if path.exists() and pd.read_parquet(path).equals(frame):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    frame.to_parquet(temporary, index=False, row_group_size=4096)
    temporary.replace(path)
    return True


def canonical(frame: pd.DataFrame) -> pd.DataFrame:
    """统一落盘列、排序与数值类型，不更改数据单位。"""
    frame = frame.loc[:, COLUMNS].copy()
    frame['date'] = pd.to_datetime(frame['date'])
    for column in FIELDS[2:] + ['upper_limit', 'lower_limit']:
        frame[column] = frame[column].astype('float64')
    if frame.duplicated(['instrument', 'date']).any():
        raise ValueError('日频快照存在重复的 instrument/date，拒绝写入。')
    return frame.sort_values(['product', 'instrument', 'date'], kind='stable').reset_index(drop=True)


def hash_file(path: Path) -> str:
    """记录迁移前二进制文件指纹，便于回溯。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


class APIError(RuntimeError):
    """保留供应商错误码，以区分权限错误和暂时性失败。"""
    def __init__(self, code: int, message: str):
        self.code = code
        super().__init__(f'Tushare code={code}: {message}')


class TushareClient:
    """使用已有 requests 依赖访问官方接口，不要求安装 SDK。"""
    def __init__(self, credential: Path, interval: float = 0.6, retries: int = 4,
                 *, token: str | None = None):
        # 显式凭证优先，不读取或修改默认凭证文件。
        if token is not None:
            self.token = token.strip()
            if not re.fullmatch(r'[A-Za-z0-9]{32,}', self.token):
                raise ValueError('手动指定的 Tushare token 无效，应为至少 32 位的字母数字字符串。')
        else:
            text = credential.read_text(encoding='utf-8-sig')
            self.token = None
            for line in text.splitlines():
                value = re.split(r'[:=：]', line.strip(), maxsplit=1)[-1].strip().strip('\'"')
                if re.fullmatch(r'[A-Za-z0-9]{32,}', value):
                    self.token = value
                    break
            if self.token is None:
                raise ValueError('凭证文件中没有有效 Tushare token。')
        self.interval, self.retries = interval, retries
        self.last_call = 0.0
        self.session = requests.Session()

    def fetch(self, api: str, **params) -> pd.DataFrame:
        """限速请求；网络和临时接口错误重试，权限错误直接报告。"""
        for attempt in range(self.retries + 1):
            time.sleep(max(0, self.interval - (time.monotonic() - self.last_call)))
            try:
                self.last_call = time.monotonic()
                response = self.session.post('https://api.tushare.pro', json={
                    'api_name': api, 'token': self.token, 'params': params, 'fields': ''}, timeout=40)
                response.raise_for_status()
                payload = response.json()
                if payload.get('code') != 0:
                    message = str(payload.get('msg', '')).replace(self.token, '[已隐藏]')
                    raise APIError(payload.get('code'), message)
                data = payload.get('data') or {}
                frame = pd.DataFrame(data.get('items') or [], columns=data.get('fields') or [])
                cap = {'fut_basic': 10000, 'fut_daily': 2000, 'ft_limit': 4000}.get(api)
                if cap and len(frame) >= cap:
                    raise ValueError(f'{api} 返回 {len(frame)} 行，达到接口上限；拒绝将可能截断的数据入库。')
                return frame
            except (requests.RequestException, APIError, ValueError) as exc:
                if isinstance(exc, APIError) and exc.code in {40203, 2002}:
                    raise
                if isinstance(exc, ValueError) and not isinstance(exc, requests.RequestException):
                    # JSON 解码失败可重试，达到行数上限属于明确的数据完整性问题。
                    if not isinstance(exc, requests.exceptions.JSONDecodeError):
                        raise
                if attempt == self.retries:
                    raise
                log(f'{api} 请求失败，第 {attempt + 1} 次重试（{type(exc).__name__}）。')
                time.sleep(min(2 ** attempt, 12))
        raise RuntimeError('无法完成请求。')


def normalize_basic(raw: pd.DataFrame, exchange: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """从合约资料构建内部四位年月合约标识；排除连续、指数和 TAS。"""
    records, mappings = [], []
    for row in raw.to_dict('records'):
        code = str(row['ts_code']).upper()
        instrument = code.split('.')[0]
        if not PLAIN.fullmatch(instrument) or 'TAS' in str(row.get('fut_code', '')).upper():
            continue
        delivery = str(row['d_month']).removesuffix('.0')
        if not re.fullmatch(r'\d{6}', delivery):
            raise ValueError(f'{code} 缺少有效交割月份。')
        list_date = pd.to_datetime(row['list_date'], format='%Y%m%d', errors='raise')
        last_date = pd.to_datetime(row['delist_date'], format='%Y%m%d', errors='raise')
        multiplier = row['multiplier'] if exchange == 'CFFEX' else row['per_unit']
        if pd.isna(list_date) or pd.isna(last_date) or list_date > last_date:
            raise ValueError(f'{code} 生命周期不完整。')
        if pd.isna(multiplier) or multiplier <= 0 or float(multiplier) != int(multiplier):
            raise ValueError(f'{code} 合约乘数无效。')
        symbol = str(row['symbol']).upper()
        end = pd.to_datetime(row.get('last_ddate'), format='%Y%m%d', errors='coerce')
        records.append(dict(instrument=instrument, product=str(row['fut_code']).upper(), exchange=exchange,
                            list_date=list_date.date(), last_trade_date=last_date.date(),
                            delivery_year=int(delivery[:4]), delivery_month=int(delivery[4:]),
                            end_deliv_date=None if pd.isna(end) else end.date(),
                            exchange_inst=symbol if exchange in {'CZCE', 'CFFEX'} else symbol.lower(),
                            multiplier=int(multiplier)))
        mappings.append(dict(ts_code=code, instrument=instrument))
    registry = pd.DataFrame(records, columns=REGISTRY_COLUMNS)
    mapping = pd.DataFrame(mappings, columns=['ts_code', 'instrument'])
    if registry.empty or registry['instrument'].duplicated().any() or mapping['ts_code'].duplicated().any():
        raise ValueError(f'{exchange} 合约资料为空或存在重复映射。')
    return registry, mapping


def normalize_bars(raw: pd.DataFrame, mapping: pd.DataFrame, registry: pd.DataFrame,
                   exchange: str, trading_date: str) -> tuple[pd.DataFrame, int]:
    """校验请求范围，明确剔除非普通合约，未知普通合约必须报错。"""
    if len(raw) >= 2000:
        raise ValueError('日行情达到接口上限，拒绝将可能截断的数据入库。')
    if raw.empty or not set(FIELDS).issubset(raw.columns):
        raise ValueError(f'{exchange} {trading_date} 行情为空或缺少字段，未推进更新位置。')
    if not raw['trade_date'].astype(str).eq(trading_date).all():
        raise ValueError('接口返回了请求日期以外的行情。')
    raw = raw.loc[:, FIELDS].copy()
    raw['ts_code'] = raw['ts_code'].astype(str).str.upper()
    local = raw['ts_code'].str.split('.').str[0]
    plain = local.str.fullmatch(PLAIN) & ~local.str.contains('TAS')
    excluded = int((~plain).sum())
    raw = raw.loc[plain]
    joined = raw.merge(mapping, on='ts_code', how='left', validate='many_to_one')
    if joined['instrument'].isna().any():
        unknown = joined.loc[joined['instrument'].isna(), 'ts_code'].unique().tolist()
        raise ValueError(f'发现未映射的普通期货合约：{unknown[:12]}；拒绝静默丢弃。')
    meta = registry[['instrument', 'product', 'exchange']]
    joined = joined.merge(meta, on='instrument', how='left', validate='many_to_one')
    if joined.empty or not joined['exchange'].eq(exchange).all():
        raise ValueError('行情没有有效普通合约或交易所不匹配。')
    joined['date'] = pd.to_datetime(trading_date, format='%Y%m%d')
    joined['upper_limit'] = float('nan')
    joined['lower_limit'] = float('nan')
    return canonical(joined), excluded


class SnapshotUpdater:
    """按交易所推进；单日失败即停止该交易所，避免最大日期掩盖中间缺口。"""
    def __init__(self, root: Path, client):
        self.root, self.client = root, client
        self.base = root / 'db/market/daily_snapshots/bar_1d/bar_1d_tushare'
        self.clean = self.base / 'cleaned'
        self.raw = self.base / 'raw'
        self.clean.mkdir(parents=True, exist_ok=True)
        self.stats = {'migrations': {}, 'exchanges': {}, 'failures': [], 'price_limits': '未探测'}


    def migrate(self, exchange: str) -> None:
        """逐值验证全部暂存分区后切换；备份和完成标记支持中断恢复。"""
        staging = self.raw / 'monthly_migration' / exchange
        manifest = staging / 'manifest.json'
        legacy = sorted(p for p in self.clean.glob(f'{exchange}_*.parquet')
                        if re.fullmatch(rf'{exchange}_[A-Z][A-Z0-9]*\.parquet', p.name))
        marker = self.clean / '.migration_in_progress'
        if not manifest.exists() and not legacy:
            return
        if not manifest.exists():
            if list(self.clean.glob(f'{exchange}_[0-9]*.parquet')):
                raise ValueError(f'{exchange} 新旧文件并存且没有迁移清单，请先检查。')
            before = canonical(pd.concat([pd.read_parquet(p) for p in legacy], ignore_index=True))
            staging.mkdir(parents=True, exist_ok=True)
            for period, part in before.groupby(before['date'].dt.strftime('%Y%m'), sort=True):
                atomic_parquet(staging / f'{exchange}_{period}.parquet', canonical(part))
            after = canonical(pd.concat([pd.read_parquet(p) for p in sorted(staging.glob('*.parquet'))], ignore_index=True))
            pd.testing.assert_frame_equal(before, after, check_exact=True)
            products = before[['product', 'exchange']].drop_duplicates().set_index('product')['exchange'].to_dict()
            audit = dict(rows=len(before), files=len(legacy), partitions=len(list(staging.glob('*.parquet'))),
                         products=products, validated_exact=True,
                         originals={p.name: hash_file(p) for p in legacy})
            atomic_json(manifest, audit)
        audit = json.loads(manifest.read_text(encoding='utf-8-sig'))
        # 已完成迁移时不复制旧分区，防止覆盖后来追加的数据。
        if (staging / 'completed.json').exists():
            if marker.exists() and marker.read_text(encoding='utf-8') == exchange:
                marker.unlink()
            return
        marker.write_text(exchange, encoding='utf-8')
        backup = self.raw / 'legacy_product_backup'
        backup.mkdir(parents=True, exist_ok=True)
        for name, digest in audit['originals'].items():
            source, target = self.clean / name, backup / name
            if source.exists():
                if hash_file(source) != digest:
                    raise ValueError(f'迁移中源文件发生变化：{name}')
                if target.exists() and hash_file(target) != digest:
                    raise ValueError(f'备份文件冲突：{name}')
                if not target.exists():
                    shutil.copy2(source, target)
                source.unlink()
        for source in sorted(staging.glob('*.parquet')):
            temporary = self.clean / (source.name + '.tmp')
            shutil.copy2(source, temporary)
            temporary.replace(self.clean / source.name)
        atomic_json(staging / 'completed.json', {'complete': True})
        marker.unlink(missing_ok=True)
        self.stats['migrations'][exchange] = audit
        log(f'{exchange} 迁移验证通过：{audit["rows"]} 行 → {audit["partitions"]} 个分区。')

    def refresh_registry(self, exchange: str) -> tuple[pd.DataFrame, pd.DataFrame]:
        """刷新合约识别资料；正式注册表只追加新合约，保留已有历史。"""
        raw = self.client.fetch('fut_basic', exchange=exchange, fut_type='1')
        atomic_parquet(self.raw / 'metadata' / f'{exchange}_fut_basic.parquet', raw)
        fresh, mapping = normalize_basic(raw, exchange)
        path = self.root / 'db/rules/instrument_registry' / f'{exchange}.parquet'
        previous = pd.read_parquet(path) if path.exists() else fresh.iloc[:0]
        added = fresh.loc[~fresh['instrument'].isin(previous['instrument'])]
        registry = pd.concat([previous, added], ignore_index=True).loc[:, REGISTRY_COLUMNS]
        registry = registry.sort_values(['product', 'delivery_year', 'delivery_month', 'instrument']).reset_index(drop=True)
        if registry['instrument'].duplicated().any():
            raise ValueError(f'{exchange} 合约注册信息重复。')
        if len(added):
            atomic_parquet(path, registry)
        self.stats['exchanges'][exchange] = {'new_registry_contracts': len(added), 'downloaded_days': 0,
                                             'cached_days': 0, 'excluded_rows': 0, 'changed_partitions': []}
        return registry, mapping

    def watermark(self, exchange: str) -> date:
        """从实际分区读取进度，不依赖可能落后的日志。"""
        files = sorted(self.clean.glob(f'{exchange}_[0-9]*.parquet'))
        if not files:
            raise ValueError(f'{exchange} 没有可供增量更新的历史，请先迁移。')
        return pd.read_parquet(files[-1], columns=['date'])['date'].max().date()

    def merge_day(self, exchange: str, incoming: pd.DataFrame) -> bool:
        """仅替换目标日；修订行情时保留已经具备的真实涨跌停价格。"""
        trading_date = incoming['date'].iloc[0]
        path = self.clean / f'{exchange}_{trading_date:%Y%m}.parquet'
        before = pd.read_parquet(path) if path.exists() else incoming.iloc[:0]
        limits = before.loc[before['date'].eq(trading_date), ['instrument', 'date', 'upper_limit', 'lower_limit']]
        if not limits.empty:
            joined = incoming.merge(limits, on=['instrument', 'date'], how='left', suffixes=('', '_old'), validate='one_to_one')
            for column in ['upper_limit', 'lower_limit']:
                joined[column] = joined[column].fillna(joined[column + '_old'])
            incoming = joined.loc[:, COLUMNS]
        after = canonical(pd.concat([before.loc[~before['date'].eq(trading_date)], incoming], ignore_index=True))
        return atomic_parquet(path, after)

    def update(self, exchange: str, end: date, start: date | None = None,
               with_limits: bool = False) -> None:
        """按交易日取数；已验证原始响应可复用，异常日下次继续补齐。"""
        registry, mapping = self.refresh_registry(exchange)
        previous = self.watermark(exchange)
        if start is not None and start > previous + timedelta(days=1):
            raise ValueError('显式开始日期不能跳过尚未入库的日期，请先完成连续增量更新。')
        begin = start or (previous + timedelta(days=1))
        stat = self.stats['exchanges'][exchange]
        stat.update(previous_max=str(previous), requested_end=str(end))
        if begin > end:
            stat['latest_date'] = str(previous)
            log(f'{exchange} 已更新到 {previous}，无需下载。')
            return
        calendars = []
        for year in range(begin.year, end.year + 1):
            left, right = max(begin, date(year, 1, 1)), min(end, date(year, 12, 31))
            calendars.append(self.client.fetch('trade_cal', exchange=exchange, start_date=f'{left:%Y%m%d}', end_date=f'{right:%Y%m%d}'))
        cal = pd.concat(calendars, ignore_index=True)
        if cal.empty or not {'cal_date', 'is_open'}.issubset(cal):
            raise ValueError(f'{exchange} 交易日历为空或格式异常。')
        expected_calendar = set(pd.date_range(begin, end).strftime('%Y%m%d'))
        if set(cal['cal_date'].astype(str)) != expected_calendar or cal['cal_date'].duplicated().any():
            raise ValueError('交易日历未完整覆盖请求区间或存在重复日期，拒绝跳过未知交易日。')
        dates = sorted(cal.loc[cal['is_open'].astype(int).eq(1), 'cal_date'].astype(str).unique())
        if dates and (dates[0] < f'{begin:%Y%m%d}' or dates[-1] > f'{end:%Y%m%d}'):
            raise ValueError('日历返回日期越界。')
        atomic_parquet(self.raw / 'metadata' / f'{exchange}_calendar.parquet', cal)
        for number, trading_date in enumerate(dates, 1):
            cache = self.raw / 'fut_daily' / f'exchange={exchange}' / f'trade_date={trading_date}.csv'
            cached = start is None and cache.exists() and cache.stat().st_size > 0
            raw = pd.read_csv(cache, encoding='utf-8-sig', dtype={'trade_date': str}, float_precision='round_trip') if cached else self.client.fetch(
                'fut_daily', exchange=exchange, trade_date=trading_date)
            if cached and raw.empty:
                cached = False
                raw = self.client.fetch('fut_daily', exchange=exchange, trade_date=trading_date)
            incoming, excluded = normalize_bars(raw, mapping, registry, exchange, trading_date)
            if with_limits:
                limits = self.client.fetch('ft_limit', exchange=exchange, trade_date=trading_date)
                if not limits.empty:
                    limits = limits[['ts_code', 'up_limit', 'down_limit']].merge(mapping, on='ts_code', validate='one_to_one')
                    incoming = incoming.drop(columns=['upper_limit', 'lower_limit']).merge(
                        limits[['instrument', 'up_limit', 'down_limit']], on='instrument', how='left', validate='one_to_one')
                    incoming = canonical(incoming.rename(columns={'up_limit': 'upper_limit', 'down_limit': 'lower_limit'}))
            if not cached:
                cache.parent.mkdir(parents=True, exist_ok=True)
                temporary = cache.with_name(cache.name + '.tmp')
                raw.to_csv(temporary, index=False, encoding='utf-8-sig')
                temporary.replace(cache)
            changed = self.merge_day(exchange, incoming)
            stat['cached_days' if cached else 'downloaded_days'] += 1
            stat['excluded_rows'] += excluded
            stat['missing_limit_rows'] = stat.get('missing_limit_rows', 0) + int(incoming['upper_limit'].isna().sum())
            name = f'{exchange}_{trading_date[:6]}.parquet'
            if changed and name not in stat['changed_partitions']:
                stat['changed_partitions'].append(name)
            stat['latest_date'] = str(pd.to_datetime(trading_date).date())
            if number % 10 == 0 or number == len(dates):
                log(f'{exchange} {number}/{len(dates)} 已完成，交易日 {trading_date}。')
        stat['latest_date'] = str(self.watermark(exchange))


def parse_date(value: str) -> date:
    """命令行支持紧凑日期和 ISO 日期。"""
    return datetime.strptime(value.replace('-', ''), '%Y%m%d').date()


def run() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--token', default=None, metavar='TOKEN', help='本次使用的 Tushare token；省略时读取默认凭证文件。')
    parser.add_argument('--exchange', choices=['all', *EXCHANGES], default='all')
    parser.add_argument('--end-date', type=parse_date)
    parser.add_argument('--start-date', type=parse_date, help='显式重取指定起始日以后的历史；默认仅追加。')
    parser.add_argument('--migrate-only', action='store_true', help='只迁移本地数据，不联网。')
    parser.add_argument('--interval', type=float, default=0.6, help='请求间隔，默认低于每分钟 120 次。')
    args = parser.parse_args()
    now = datetime.now(timezone(timedelta(hours=8)))
    latest_closed_day = now.date() if now.hour >= 18 else now.date() - timedelta(days=1)
    end = min(args.end_date or latest_closed_day, latest_closed_day)
    if args.start_date and args.start_date > end:
        parser.error('开始日期不能晚于结束日期。')
    if args.interval < 0.5:
        parser.error('请求间隔不得小于 0.5 秒。')
    exchanges = EXCHANGES if args.exchange == 'all' else [args.exchange]
    client = None if args.migrate_only else TushareClient(ROOT / 'db/rules_ingestion/supplements/API凭证.txt', args.interval, token=args.token)
    updater = SnapshotUpdater(ROOT, client)
    run_id = now.strftime('%Y%m%d_%H%M%S')
    marker = updater.clean / '.migration_in_progress'
    if marker.exists() and marker.read_text(encoding='utf-8') not in exchanges:
        raise ValueError('其他交易所存在未完成迁移，请先不指定 --exchange 运行以恢复。')
    with_limits = False
    if client:
        try:
            client.fetch('ft_limit', exchange='SHFE', trade_date=f'{end:%Y%m%d}')
            with_limits = True
            updater.stats['price_limits'] = '有权限，使用 ft_limit；源端缺失仍保留为空'
        except APIError as exc:
            if exc.code != 40203:
                raise
            updater.stats['price_limits'] = 'ft_limit 无权限；保留历史值，新增日期缺失并报告'
            log(updater.stats['price_limits'])
    try:
        for exchange in exchanges:
            try:
                updater.migrate(exchange)
                if client:
                    updater.update(exchange, end, args.start_date, with_limits)
            except Exception as exc:
                # 单个交易所失败不阻止其他交易所，但整体退出码非零。
                message = str(exc)
                if client:
                    message = message.replace(client.token, '[已隐藏]')
                updater.stats['failures'].append({'exchange': exchange, 'error': message})
                log(f'{exchange} 更新失败：{message}')
                if (updater.clean / '.migration_in_progress').exists():
                    break
    finally:
        updater.stats['requested_end'] = str(end)
        updater.stats['finished_at'] = datetime.now(timezone(timedelta(hours=8))).isoformat()
        report = updater.raw / 'summaries' / f'monthly_update_{run_id}.json'
        atomic_json(report, updater.stats)
        log(f'执行报告：{report.relative_to(ROOT)}')
    return 1 if updater.stats['failures'] else 0


@contextmanager
def update_lock(root: Path):
    """操作系统释放的文件锁，进程崩溃后无需手工清理即可续跑。"""
    lock = root / 'db/market/daily_snapshots/bar_1d/bar_1d_tushare/raw/update.lock'
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open('a+b') as handle:
        if handle.tell() == 0:
            handle.write(b'0')
            handle.flush()
        handle.seek(0)
        if sys.platform == 'win32':
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError('已有日频快照更新任务运行，请等待其完成。') from exc
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def main() -> int:
    """避免两个更新进程互相覆盖同一月份。"""
    with update_lock(ROOT):
        return run()


if __name__ == '__main__':
    sys.exit(main())
