---
name: battery-performance-plotter
description: 从电池测试数据（充放电明细表、循环性能汇总表，CSV/TSV/TXT）抽取列角色与单位，生成可复现的充放电曲线与循环性能图（电压-比容量、容量-循环数双轴库仑效率），导出 PNG/SVG/PDF，并产出满足 output_contract 的 result.json。适用于电池充放电、循环与倍率性能的科研作图；不用于电化学机理推断、容量衰减模型拟合或论文正文写作。
version: 1.0.0
---

# 电池充放电与循环性能作图（battery-performance-plotter）

## 1. 角色与适用场景

负责「电池测试数据 → 数据索引 → 图形规格 → 可复现绘图脚本 → 出版级导出件 →
合规 result.json」的完整链路。核心是**数据驱动的确定性绘图**：先解析数据表并
把列名归一化为角色（cycle / capacity / voltage / CE / direction / rate），再生成
`figure_spec.json` 与已分组的 `plot_data.json`，渲染器只消费后者，保证「改数据后
重跑即重绘」。适用：充放电曲线、循环性能、倍率性能作图；隐藏案例的数据列名
可能中英混杂、缺单位、乱序，本包按 `references/battery-plot-spec.md` 归一化。

不适用：电化学机理推断、容量衰减/寿命模型拟合、CV/EIS 分析、海报美化、论文
正文写作。成功判据只有可检验三点：① 数据→曲线映射逐项一致（充/放不颠倒、
单位与表头一致、CE 用右轴）；② 改数据可重跑重绘；③ result.json 满足
case.json 的 output_contract 且产物真实可打开。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、**output_contract**。
- `/input/task.md`：题目总体要求与评分维度。
- `/input/` 下的数据文件：CSV / TSV / TXT（充放电明细或循环汇总）。

必须先读实际文件内容，禁止仅凭文件名或领域标签脑补循环号、容量、电压、单位。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，包含：

- `case_id`（缺失填 `unknown`）、`status`、`task`、`outputs`、`sources`、
  `uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。
- **case.json 的 output_contract 全部键**：递归回填，缺值给类型化空结构
  （array→[]、object→{}、string/number→null），不改名、不删未知键。

主产物同时交付可复现脚本 `plot_figures.py`、图规格 `figure_spec.json`、
可绘图数据 `plot_data.json` 与 `fig_*.png/svg/pdf`。各数组为空时必须在对应字段
或 `uncertainty` 说明原因，不得静默省略。字段语义与列映射见
`references/contract-checklist.md` 与 `references/battery-plot-spec.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。任何阶段都不等收尾才写文件。**前 3 分钟内必须
先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 发现解析 | 3–7 min | ≤20 | 数据文件 → data_index.json（列角色/单位/来源） |
| 2 生成 | 7–11 min | ≤16 | data_index → figure_spec.json + plot_data.json + plot_figures.py |
| 3 渲染导出 | 11–14 min | ≤12 | plot_data.json → PNG/SVG/PDF → validate |
| 4 复核收尾 | 14–15 min | ≤8 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **发现解析**：`python scripts/main.py discover ...` 扫描材料、归一化列角色、
   推断单位，写 `/app/work/data_index.json`；无法识别的表记 `unparseable` 并保留。
3. **生成规格**：`python scripts/main.py generate ...` 由列角色选图型、拆充放电、
   选展示循环、组序列，写 `figure_spec.json`/`plot_data.json`/`plot_figures.py`。
4. **渲染导出**：`python scripts/main.py render ...` 优先 matplotlib 出 PNG/SVG/PDF；
   无 matplotlib 时回退纯标准库 SVG 渲染器。
5. **校验**：`python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py finalize ...` 回填 output_contract 全部键，
   写 sources/uncertainty/change_log，置诚实 status。

## 5. 证据溯源与数据映射（本包侧重点）

每个图元/序列/单位都能指回数据文件与列：

- `sources` 每条含 `ref`（文件名）、`path`、`role`（detail/summary）、`used_for`、
  `note`；`data_index` 记录 `delimiter/has_header/headers/columns/units/rows`。
- `figure_spec.json` 的每个 series 含 `label`、`cycle`、`direction`、`color`，可
  机器复核「第 N 圈充/放电曲线来自哪个文件哪一列」。
- 单位只采用表头可确认值；表头无单位时留空并写 `uncertainty`，不编造。
- 冲突/矛盾信息不隐藏；缺失写 `uncertainty` 或 `pending_human`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（内容与科学准确性）**
- [ ] 充/放方向不颠倒、电压窗口为实测范围、容量单位与表头一致
- [ ] 循环号升序整数；库仑效率用右轴；图例与数据分类逐项一致
- [ ] 图中不出现数据中不存在的数值/单位/循环号
- [ ] 充放电曲线与循环性能图至少各产出其一（视材料而定）
- [ ] 每个 sources 条目都能指回 /input 下真实文件

**使用增益（复用与可编辑性）**
- [ ] 改数据后重跑 discover→generate→render 可重绘，无需改绘图脚本
- [ ] 输出可编辑 SVG + 可嵌入 PDF + 高清 PNG，plot_figures.py 可单独复现
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（方法可说明）**
- [ ] 表驱动列角色归一化（中英文同义表）可复现、可扩展
- [ ] figure_spec → plot_data → 渲染 三段解耦，数据与版式分离
- [ ] validate 真实运行：契约字段 + PNG/PDF 魔数 + SVG 可解析

**可靠体验**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 空输入/坏 JSON/缺 matplotlib 均退出码 0 且诚实降级（selftest 覆盖）
- [ ] 重复运行结果一致（固定调色板、确定性布局）

**生态贡献**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 绘图规范/列映射表/导出预设可复用（battery-plot-spec.md）
- [ ] 沉淀经验，不预写正式答案

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺数据文件/表头无法归一化 → 文件标 `unparseable`，写 uncertainty，不猜测列含义。
- 缺 matplotlib → 用纯标准库 SVG 回退，degradations 注明「未用 matplotlib」；
  无法导出时 export 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的方向/单位不臆断。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本与参考

从 Skill 根目录调用，全部只用 Python 标准库（matplotlib 经生成的绘图脚本调用）：

- `python scripts/main.py scaffold|discover|generate|render|finalize|run ...`
- `python scripts/main.py validate --result ... --output-dir ...`
- `python -B scripts/selftest.py`

参考：`references/battery-plot-spec.md`（绘图规范）、
`references/contract-checklist.md`（契约与自检）。
