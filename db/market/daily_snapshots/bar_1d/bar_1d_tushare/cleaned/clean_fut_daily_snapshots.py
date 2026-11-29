"""旧的按品种全量重建入口已停用，避免重新生成旧布局并覆盖审计记录。

使用 scripts/update_daily_snapshots.py 完成月度迁移和增量更新。
历史修订使用该脚本的 --start-date 与 --end-date 参数。
"""


def main() -> None:
    """明确引导至当前受维护的更新入口。"""
    raise SystemExit(
        '旧日频快照清洗入口已停用。请从仓库根目录运行：'
        'python scripts/update_daily_snapshots.py；'
        '显式历史修订可指定 --start-date 和 --end-date。'
    )


if __name__ == '__main__':
    main()
