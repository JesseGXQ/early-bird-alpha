# README 图表与数据展示

根目录 `README.md` 中的图、数据表和统计数字由本目录的脚本生成。**不要手工编辑 `assets/` 里的 PNG**：数据或研究口径变化时，重跑脚本即可。

## 目录

```text
docs/readme/
├── plot_style.py             # 统一 rcParams 与图形清理（数据图、研究图共用）
├── build_data_figures.py     # 数据资产统计 + 三张数据图 + 表格 markdown
├── build_research_figures.py # 执行研究 notebook 的临时副本并抓取六张研究图
├── stats.json                # 数据资产统计（build_data_figures.py 生成）
├── tables/                   # README 中三张表的 markdown 原文
└── assets/                   # README 引用的全部图片
```

## 重新生成

在仓库根目录、Conda `base` 环境中执行。

数据部分（约 1 分钟，只读 `db/`）：

```powershell
python docs/readme/build_data_figures.py
```

会重写 `assets/data_*.png`、`tables/*.md` 与 `stats.json`。README 里的表格若与 `tables/` 不一致，以脚本输出为准手动同步。

研究部分（约 15~20 分钟）：

```powershell
python docs/readme/build_research_figures.py
```

脚本会把 `research/notebooks/202611/single_factor_research_standard_reorganized.ipynb` 复制到系统临时目录，注入统一样式并覆盖其中的 `show_fig()`，执行完后按图标题抓取六张图写入 `assets/research_*.png`。原 notebook 不会被修改，临时文件随进程结束删除。

研究图脚本依赖 Jupyter 运行栈（`nbclient` / `nbformat`），属于文档维护依赖，未写入 `environment.yml`；在已安装 Jupyter 的环境中可直接运行。

## 注意

- 研究图与 notebook 同源：图中数字应与 notebook 输出一致；若 notebook 的研究窗口或协议发生变化，需要同步检查 README 图注里的数字。
- `assets/` 需要提交到 Git（README 依赖相对路径），单张图尽量控制在 600 KB 以内。
- 新增图片时，同步更新本文件的目录说明和 README 的图注编号。
