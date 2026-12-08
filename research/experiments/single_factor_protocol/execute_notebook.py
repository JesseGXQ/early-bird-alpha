"""在独立 Jupyter 内核中执行 notebook，并在每个 cell 之后落盘。

用法（仓库根目录、Conda base）::

    python research/experiments/single_factor_protocol/execute_notebook.py \
        --notebook research/notebooks/202611/momentum_factor.ipynb
    python research/experiments/single_factor_protocol/execute_notebook.py \
        --notebook research/experiments/single_factor_protocol/_smoke/momentum_factor.ipynb

`--through` 只用于分阶段调试：执行到指定 cell 索引（含）为止。每个 cell 执行完
立刻写回文件，异常中断时已完成的输出不会丢。
"""
from __future__ import annotations

from pathlib import Path
import argparse
import os
import time

import nbformat
from nbclient import NotebookClient

ROOT = Path(__file__).resolve().parents[3]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--notebook', required=True)
    parser.add_argument('--through', type=int, default=None,
                        help='仅用于分阶段调试：执行至该单元格（含）。')
    args = parser.parse_args()
    os.chdir(ROOT)
    path = (ROOT / args.notebook).resolve()
    notebook = nbformat.reads(path.read_text(encoding='utf-8-sig'), as_version=4)
    client = NotebookClient(
        notebook, timeout=None, kernel_name='python3',
        resources={'metadata': {'path': str(ROOT)}},
    )
    started = time.perf_counter()
    with client.setup_kernel():
        for index, cell in enumerate(notebook.cells):
            if args.through is not None and index > args.through:
                break
            if cell.cell_type != 'code':
                continue
            print(f'[cell {index}] {cell.source.splitlines()[0][:95]}', flush=True)
            try:
                client.execute_cell(cell, index)
            finally:
                nbformat.write(notebook, path)
            for output in cell.get('outputs', []):
                if output.output_type == 'stream':
                    text = output.get('text', '')
                    print(text[-1200:], end='' if text.endswith('\n') else '\n',
                          flush=True)
    print(f'执行完成：{time.perf_counter() - started:.1f}s；{path}', flush=True)


if __name__ == '__main__':
    main()
