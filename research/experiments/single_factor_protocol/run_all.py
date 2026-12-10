"""按协议顺序执行四份单因子 notebook（串行，失败即停）。

用法（仓库根目录、Conda base）::

    python research/experiments/single_factor_protocol/run_all.py
    python research/experiments/single_factor_protocol/run_all.py --only momentum_factor

每份 notebook 由 `execute_notebook.py` 在独立内核中执行，逐 cell 落盘。
"""
from __future__ import annotations

from pathlib import Path
import argparse
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
NOTEBOOK_DIR = ROOT / 'research/notebooks/202611'
DEFAULT_ORDER = [
    'momentum_factor',
    'curve_slope',
    'receipt_change',
    'roll_yield_factor',
    'open_interest_exhaustion',
    'seasonal_receipt_scarcity',
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--only', default=None)
    parser.add_argument('--names', default=None,
                        help='逗号分隔的 notebook 名，按给定顺序执行。')
    args = parser.parse_args()
    if args.names:
        names = [name.strip() for name in args.names.split(',') if name.strip()]
    elif args.only:
        names = [args.only]
    else:
        names = DEFAULT_ORDER
    executor = Path(__file__).with_name('execute_notebook.py')

    for name in names:
        notebook = NOTEBOOK_DIR / f'{name}.ipynb'
        if not notebook.exists():
            raise FileNotFoundError(notebook)
        print(f'===== {name} =====', flush=True)
        completed = subprocess.run(
            [sys.executable, str(executor),
             '--notebook', str(notebook.relative_to(ROOT))],
            cwd=ROOT,
        )
        if completed.returncode != 0:
            print(f'{name} 执行失败，后续 notebook 不再执行。', flush=True)
            raise SystemExit(completed.returncode)
    print('全部 notebook 执行完成。', flush=True)


if __name__ == '__main__':
    main()
