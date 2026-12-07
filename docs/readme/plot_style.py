"""README 图表的统一视觉样式。

数据图与从研究 notebook 重渲染的图共用这一套 rcParams，
保证 README 同一页里的图属于同一个视觉体系。
"""

from __future__ import annotations

import warnings

from matplotlib.image import AxesImage

import matplotlib.pyplot as plt

PALETTE = [
    '#1f4e79', '#c0504d', '#9bbb59', '#8064a2',
    '#4bacc6', '#f79646', '#2e75b6', '#a5a5a5',
]
INK = '#1a1a1a'
MUTED = '#6b6b6b'
GRID = '#e8e8e8'
SPINE = '#d0d0d0'
DPI = 200


def apply_style() -> None:
    """设置全局 rcParams。"""
    plt.rcParams.update({
        'font.sans-serif': ['Microsoft YaHei', 'SimHei', 'DejaVu Sans'],
        'axes.unicode_minus': False,
        'figure.dpi': DPI,
        'savefig.dpi': DPI,
        'savefig.facecolor': 'white',
        'font.size': 11,
        'axes.titlesize': 12.5,
        'axes.titleweight': 'semibold',
        'axes.titlecolor': INK,
        'axes.labelsize': 10.5,
        'axes.labelcolor': MUTED,
        'axes.edgecolor': SPINE,
        'axes.linewidth': 0.9,
        'axes.spines.top': False,
        'axes.spines.right': False,
        'axes.grid': True,
        'grid.color': GRID,
        'grid.linewidth': 0.7,
        'axes.axisbelow': True,
        'xtick.color': MUTED,
        'ytick.color': MUTED,
        'legend.frameon': False,
        'legend.fontsize': 9.5,
        'lines.linewidth': 1.4,
        'figure.facecolor': 'white',
    })


def style_axes(ax, title: str | None = None) -> None:
    """清理单个坐标轴：只保留水平网格，标题左对齐。"""
    ax.grid(axis='x', visible=False)
    ax.set_axisbelow(True)
    if title:
        ax.set_title(title, loc='left', pad=12)


def style_figure(fig, tight: bool = True) -> None:
    """统一清理 figure 内的所有坐标轴（跳过 colorbar）。"""
    for ax in fig.axes:
        if ax.get_label() == '<colorbar>':
            continue
        ax.set_axisbelow(True)
        has_image = any(
            isinstance(child, AxesImage) for child in ax.get_children())
        if has_image:
            ax.grid(False)
        else:
            ax.grid(True, color=GRID, linewidth=0.7)
            ax.grid(axis='x', visible=False)
        for side in ('top', 'right'):
            ax.spines[side].set_visible(False)
        ax.spines['left'].set_color(SPINE)
        ax.spines['bottom'].set_color(SPINE)
        ax.tick_params(colors=MUTED, labelsize=9.5)
        if ax.get_title():
            title = ax.get_title()
            ax.set_title('')
            ax.set_title(title, loc='left', fontsize=12.5,
                         fontweight='semibold', color=INK, pad=10)
    if tight:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            try:
                fig.tight_layout()
            except Exception:
                pass
