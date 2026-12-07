"""重渲染 README 中的研究图。

做法：把单因子研究 notebook 复制到系统临时目录，注入统一样式并覆盖它的
``show_fig()``，完整执行一遍后，把 README 需要的六张图抓到
``docs/readme/assets/``。原 notebook 不会被修改，中间产物也不会留在仓库里。

研究协议与 notebook 完全同源，因此图上的数字不会与 notebook 产生两套口径；
代价是脚本要跑一遍完整研究（约 15~20 分钟）。

用法（仓库根目录、Conda base）：::

    python docs/readme/build_research_figures.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from string import Template

import nbformat
from nbclient import NotebookClient

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ASSETS = HERE / 'assets'
ASSETS.mkdir(parents=True, exist_ok=True)

NOTEBOOK = (
    REPO / 'research' / 'notebooks' / '202611'
    / 'single_factor_research_standard_reorganized.ipynb'
)

INJECTED = Template('''
# ---- README 重渲染注入：统一样式并把 figure 落盘（只作用于临时副本） ----
import importlib.util as _ilu
import json as _json
import os as _os
import sys as _sys
import warnings as _warnings
from pathlib import Path as _Path

import matplotlib.pyplot as _plt

_repo = _Path('$repo')
if str(_repo) not in _sys.path:
    _sys.path.insert(0, str(_repo))

_spec = _ilu.spec_from_file_location(
    'readme_plot_style', _repo / 'docs' / 'readme' / 'plot_style.py')
_style = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_style)
_style.apply_style()
_plt.rcParams['savefig.dpi'] = 200

_FIG_DIR = _Path(_os.environ['EARLY_BIRD_README_FIG_DIR'])
_FIG_DIR.mkdir(parents=True, exist_ok=True)
_MANIFEST = []


def show_fig(fig, dpi=None, tight=True):
    """替换 notebook 的展示函数：统一清理后直接落盘。"""
    _style.style_figure(fig, tight=tight)
    index = len(_MANIFEST)
    name = f'fig_{index:02d}.png'
    fig.savefig(_FIG_DIR / name, dpi=200, facecolor='white',
                bbox_inches='tight')
    _MANIFEST.append({
        'file': name,
        'titles': [ax.get_title(loc='left') for ax in fig.axes
                   if ax.get_title(loc='left')],
    })
    (_FIG_DIR / 'manifest.json').write_text(
        _json.dumps(_MANIFEST, ensure_ascii=False, indent=2),
        encoding='utf-8')
    _plt.close(fig)
''')

# 目标文件名 -> (标题必须包含的关键词, 标题必须排除的关键词)
SELECTIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    'research_universe.png': (('样本覆盖',), ()),
    'research_ic.png': (('滚动', 'IC'), ()),
    'research_ic_decay.png': (('ICIR',), ()),
    'research_nav.png': (('NAV', 'CS'), ('Walk-forward',)),
    'research_scan.png': (('Sharpe', 'anchor'), ()),
    'research_walkforward.png': (('Walk-forward', 'NAV'), ()),
}


def _pick(manifest: list[dict], needles: tuple[str, ...],
          exclude: tuple[str, ...]) -> dict | None:
    for item in manifest:
        text = ' | '.join(item['titles'])
        if all(needle in text for needle in needles) and not any(
                blocked in text for blocked in exclude):
            return item
    return None


def main() -> None:
    if not NOTEBOOK.exists():
        raise FileNotFoundError(f'找不到研究 notebook：{NOTEBOOK}')

    notebook = nbformat.read(NOTEBOOK, as_version=4)
    anchor = next(
        (index for index, cell in enumerate(notebook.cells)
         if cell.cell_type == 'code' and 'def show_fig' in cell.source),
        None,
    )
    if anchor is None:
        raise RuntimeError('notebook 中找不到 show_fig 定义，无法注入样式。')
    notebook.cells.insert(
        anchor + 1,
        nbformat.v4.new_code_cell(
            INJECTED.substitute(repo=str(REPO).replace('\\', '/'))),
    )

    with tempfile.TemporaryDirectory(prefix='early-bird-readme-') as tmp:
        figure_dir = Path(tmp) / 'figures'
        os.environ['EARLY_BIRD_README_FIG_DIR'] = str(figure_dir)

        client = NotebookClient(
            notebook,
            timeout=7200,
            kernel_name='python3',
            resources={'metadata': {'path': str(REPO)}},
        )
        print('开始执行研究 notebook（约 15~20 分钟）……', flush=True)
        client.execute()

        manifest_path = figure_dir / 'manifest.json'
        if not manifest_path.exists():
            raise RuntimeError('notebook 执行完成，但没有抓到任何图。')
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))

        print(f'共抓到 {len(manifest)} 张图，按标题选取 README 用图：')
        for item in manifest:
            print(f"  {item['file']}  {' / '.join(item['titles'])[:80]}")
        missing = []
        for target, (needles, exclude) in SELECTIONS.items():
            item = _pick(manifest, needles, exclude)
            if item is None:
                missing.append(target)
                print(f'  [缺失] {target}  关键词={needles}')
                continue
            shutil.copyfile(figure_dir / item['file'], ASSETS / target)
            print(f"  {target:<26} <- {item['file']}  "
                  f"{' / '.join(item['titles'])[:70]}")

        if missing:
            raise RuntimeError(f'以下图没有在 notebook 输出中找到：{missing}')

    print(f'\n研究图已写入：{ASSETS}')


if __name__ == '__main__':
    main()
