"""快照迁移、增量续跑和历史修订的离线验证。"""
from pathlib import Path

import pandas as pd
import pytest

from scripts.update_daily_snapshots import (
    COLUMNS, FIELDS, SnapshotUpdater, canonical, normalize_bars, normalize_basic,
)


def bars(day='20260626', price=10.):
    data = {name: [float(price)] for name in FIELDS[2:]}
    data.update(instrument=['RB2701'], date=pd.to_datetime([day]), exchange=['SHFE'],
                product=['RB'], upper_limit=[12.], lower_limit=[8.])
    return canonical(pd.DataFrame(data))


def setup_legacy(root):
    directory = root / 'db/market/daily_snapshots/bar_1d/bar_1d_tushare/cleaned'
    directory.mkdir(parents=True)
    original = pd.concat([bars('20251231'), bars()], ignore_index=True)
    original.to_parquet(directory / 'SHFE_RB.parquet', index=False)
    return directory, original


def basic():
    return pd.DataFrame([dict(ts_code='RB2701.SHF', symbol='rb2701', fut_code='RB',
                              d_month='202701', list_date='20260101', delist_date='20270115',
                              last_ddate='20270120', per_unit=10., multiplier=None)])


def raw_bars(day, price=10.):
    raw = {name: [price] for name in FIELDS[2:]}
    return pd.DataFrame(dict(ts_code=['RB2701.SHF'], trade_date=[day], **raw))


class Client:
    def __init__(self, fail=None):
        self.fail = fail
        self.calls = []
        self.price = 10.

    def fetch(self, api, **params):
        self.calls.append((api, params))
        if api == 'fut_basic':
            return basic()
        if api == 'trade_cal':
            dates = pd.date_range(params['start_date'], params['end_date']).strftime('%Y%m%d').tolist()
            return pd.DataFrame(dict(cal_date=dates, is_open=[int(d in {'20260629', '20260630'}) for d in dates]))
        if self.fail == params['trade_date']:
            raise RuntimeError('测试模拟接口中断')
        return raw_bars(params['trade_date'], self.price)


def test_migration_exact_and_completed_rerun_does_not_rollback(tmp_path):
    directory, original = setup_legacy(tmp_path)
    updater = SnapshotUpdater(tmp_path, None)
    updater.migrate('SHFE')
    migrated = canonical(pd.concat([pd.read_parquet(p) for p in directory.glob('*.parquet')], ignore_index=True))
    pd.testing.assert_frame_equal(migrated, canonical(original), check_exact=True)
    assert not (directory / 'SHFE_RB.parquet').exists()
    assert not (directory / 'catalog.json').exists()
    assert (updater.raw / 'legacy_product_backup/SHFE_RB.parquet').exists()
    updater.merge_day('SHFE', bars('20260629'))
    checksum = (directory / 'SHFE_202606.parquet').read_bytes()
    SnapshotUpdater(tmp_path, None).migrate('SHFE')
    assert (directory / 'SHFE_202606.parquet').read_bytes() == checksum
    assert not (directory / 'catalog.json').exists()


def test_interrupted_migration_resumes(tmp_path, monkeypatch):
    import scripts.update_daily_snapshots as module
    directory, original = setup_legacy(tmp_path)
    updater = SnapshotUpdater(tmp_path, None)
    real_copy = module.shutil.copy2

    def interrupt(source, target):
        if str(target).endswith('.parquet.tmp'):
            raise OSError('测试模拟迁移中断')
        return real_copy(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(module.shutil, 'copy2', interrupt)
        with pytest.raises(OSError, match='迁移中断'):
            updater.migrate('SHFE')
    assert (directory / '.migration_in_progress').exists()
    SnapshotUpdater(tmp_path, None).migrate('SHFE')
    assert not (directory / '.migration_in_progress').exists()
    result = canonical(pd.concat([pd.read_parquet(p) for p in directory.glob('*.parquet')], ignore_index=True))
    pd.testing.assert_frame_equal(result, canonical(original), check_exact=True)


def test_failure_resume_idempotence_and_explicit_refresh(tmp_path):
    directory, _ = setup_legacy(tmp_path)
    client = Client(fail='20260630')
    updater = SnapshotUpdater(tmp_path, client)
    updater.migrate('SHFE')
    untouched = (directory / 'SHFE_202512.parquet').read_bytes()
    with pytest.raises(RuntimeError, match='接口中断'):
        updater.update('SHFE', pd.Timestamp('20260630').date())
    assert updater.watermark('SHFE') == pd.Timestamp('20260629').date()
    client.fail = None
    updater.update('SHFE', pd.Timestamp('20260630').date())
    assert updater.watermark('SHFE') == pd.Timestamp('20260630').date()
    checksum = (directory / 'SHFE_202606.parquet').read_bytes()
    client.calls.clear()
    updater.update('SHFE', pd.Timestamp('20260630').date())
    assert all(api != 'fut_daily' for api, _ in client.calls)
    assert (directory / 'SHFE_202606.parquet').read_bytes() == checksum
    assert not (directory / 'catalog.json').exists()
    client.price = 11.
    updater.update('SHFE', pd.Timestamp('20260630').date(), pd.Timestamp('20260629').date())
    result = pd.read_parquet(directory / 'SHFE_202606.parquet')
    assert result.loc[result['date'].eq('2026-06-29'), 'close'].item() == 11.
    assert result.loc[result['date'].eq('2026-06-26'), 'upper_limit'].item() == 12.
    assert (directory / 'SHFE_202512.parquet').read_bytes() == untouched
    assert result.columns.tolist() == COLUMNS
    assert not (directory / 'catalog.json').exists()


def test_unknown_plain_contract_is_not_silently_dropped():
    registry, mapping = normalize_basic(basic(), 'SHFE')
    raw = raw_bars('20260629')
    raw.loc[0, 'ts_code'] = 'ZZ2701.SHF'
    with pytest.raises(ValueError, match='未映射'):
        normalize_bars(raw, mapping, registry, 'SHFE', '20260629')
    raw.loc[0, 'ts_code'] = 'RB2701.SHF'
    with pytest.raises(ValueError, match='请求日期'):
        normalize_bars(raw, mapping, registry, 'SHFE', '20260630')


def test_continuous_and_tas_are_excluded_but_duplicates_fail():
    registry, mapping = normalize_basic(basic(), 'SHFE')
    raw = pd.concat([raw_bars('20260629')] * 3, ignore_index=True)
    raw.loc[1, 'ts_code'] = 'RB.SHF'
    raw.loc[2, 'ts_code'] = 'SCTAS2701.INE'
    result, excluded = normalize_bars(raw, mapping, registry, 'SHFE', '20260629')
    assert len(result) == 1 and excluded == 2
    with pytest.raises(ValueError, match='重复'):
        normalize_bars(pd.concat([raw_bars('20260629')] * 2), mapping, registry, 'SHFE', '20260629')

def test_explicit_start_cannot_skip_unfilled_dates(tmp_path):
    setup_legacy(tmp_path)
    updater = SnapshotUpdater(tmp_path, Client())
    updater.migrate('SHFE')
    with pytest.raises(ValueError, match='不能跳过'):
        updater.update('SHFE', pd.Timestamp('20260710').date(), pd.Timestamp('20260701').date())
    assert updater.watermark('SHFE') == pd.Timestamp('20260626').date()


def test_incomplete_calendar_does_not_advance_watermark(tmp_path):
    class IncompleteClient(Client):
        def fetch(self, api, **params):
            result = super().fetch(api, **params)
            return result.iloc[1:] if api == 'trade_cal' else result

    setup_legacy(tmp_path)
    updater = SnapshotUpdater(tmp_path, IncompleteClient())
    updater.migrate('SHFE')
    with pytest.raises(ValueError, match='未完整覆盖'):
        updater.update('SHFE', pd.Timestamp('20260630').date())
    assert updater.watermark('SHFE') == pd.Timestamp('20260626').date()


def test_update_lock_rejects_concurrency_and_releases(tmp_path):
    from scripts.update_daily_snapshots import update_lock
    with update_lock(tmp_path):
        with pytest.raises((RuntimeError, BlockingIOError)):
            with update_lock(tmp_path):
                pytest.fail('第二个更新任务不应取得同一把锁')
    with update_lock(tmp_path):
        pass

def test_manual_token_overrides_default_without_reading_file(tmp_path):
    """默认凭证文件不存在时，手动传入仍可初始化客户端。"""
    from scripts.update_daily_snapshots import TushareClient
    token = 'MANUAL' * 8
    client = TushareClient(tmp_path / 'missing_credentials.txt', token=f' {token} ')
    assert client.token == token


def test_omitted_token_uses_default_file(tmp_path):
    """未传手动凭证时维持原文件解析方式。"""
    from scripts.update_daily_snapshots import TushareClient
    token = 'DEFAULT' * 8
    credential = tmp_path / 'credentials.txt'
    credential.write_text(f'Tushare TOKEN:\n{token}\n', encoding='utf-8')
    assert TushareClient(credential).token == token


@pytest.mark.parametrize('token', ['', ' ', 'short', 'invalid-token-' * 4])
def test_invalid_manual_token_does_not_fall_back_or_echo_secret(tmp_path, token):
    """显式无效凭证必须报错，不能静默使用默认凭证。"""
    from scripts.update_daily_snapshots import TushareClient
    credential = tmp_path / 'credentials.txt'
    credential.write_text('DEFAULT' * 8, encoding='utf-8')
    with pytest.raises(ValueError, match='手动指定的 Tushare token 无效') as error:
        TushareClient(credential, token=token)
    if token.strip():
        assert token not in str(error.value)


def test_manual_token_reaches_request_and_is_redacted_from_error(tmp_path):
    """请求使用手动凭证，供应商错误回显的凭证也应隐藏。"""
    from types import SimpleNamespace
    from scripts.update_daily_snapshots import APIError, TushareClient
    token = 'MANUAL' * 8
    client = TushareClient(tmp_path / 'missing_credentials.txt', token=token)

    def post(url, *, json, timeout):
        assert json['token'] == token
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {
            'code': 40203, 'msg': f'测试权限错误 {token}',
        })

    client.session = SimpleNamespace(post=post)
    with pytest.raises(APIError) as error:
        client.fetch('fut_daily', exchange='SHFE', trade_date='20260630')
    assert token not in str(error.value)
    assert '[已隐藏]' in str(error.value)


def test_cli_passes_manual_token_without_logging_it(tmp_path, monkeypatch, capsys):
    """命令行手动凭证能够进入完整更新流程，且不进入执行输出和报告。"""
    import json
    import scripts.update_daily_snapshots as module
    setup_legacy(tmp_path)
    supplied = 'MANUAL' * 8
    captured = {}

    class CLIClient(Client):
        token = supplied

        def fetch(self, api, **params):
            if api == 'ft_limit':
                raise module.APIError(40203, '测试凭证没有涨跌停接口权限')
            return super().fetch(api, **params)

    def make_client(credential, interval=0.6, *, token=None):
        captured.update(credential=credential, token=token)
        return CLIClient()

    monkeypatch.setattr(module, 'ROOT', tmp_path)
    monkeypatch.setattr(module, 'TushareClient', make_client)
    monkeypatch.setattr(module.sys, 'argv', [
        'update_daily_snapshots.py', '--token', supplied,
        '--exchange', 'SHFE', '--end-date', '20260630',
    ])
    assert module.run() == 0
    assert captured['token'] == supplied
    assert supplied not in capsys.readouterr().out
    reports = list((tmp_path / 'db/market/daily_snapshots/bar_1d/bar_1d_tushare/raw/summaries').glob('monthly_update_*.json'))
    assert len(reports) == 1
    report = reports[0].read_text(encoding='utf-8')
    assert not json.loads(report)['failures']
    assert supplied not in report
    assert not captured['credential'].exists()
