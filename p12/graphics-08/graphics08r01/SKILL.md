---
name: sample-count-errorbar
description: 从科研材料（case.json 内嵌表、CSV/TSV/JSON、Markdown 表、PDF、文本中的 mean±sd 描述）抽取生物实验样本计数（组别、均值、误差、样本量、单位），生成并导出分层可编辑的柱状图+误差线 SVG，并产出 PNG/PDF 与可溯源 result.json。核心强化点是证据溯源：每条数值结论都带 locator 与逐字 quote，图元与证据通过 data-evidence-id 互指。适用于样本计数、菌落/细胞计数、CFU 等误差线柱状图；不用于统计检验计算、机制图或海报美化。
version: 2.0.0
---

# 科研绘图：生物实验样本计数与误差线（sample-count-errorbar）

## 1. 角色与何时使用

负责「来源材料 → 数据抽取 → 柱状图+误差线 → 合规导出件」完整链路：
识别组别、均值、误差（SD/SEM/CI）、样本量 n 与单位，按图面语法布局，
保证图例/坐标/数值与来源逐项一致，交付可编辑源文件与可打开导出件，
并把每条科学结论指回材料的 locator 与逐字 quote。

适用：样本计数、细胞/菌落/CFU 计数、qPCR 计数等分类柱状图 + 误差线。
不适用：统计检验（t/ANOVA 计算与检验方法选择）、机制图/流程图、海报美化、
论文正文写作。判定成功不看美观，看三点可检验标准：
① 图中每个实体、数值、单位、n、误差方向都可溯源；
② 图例、配色、坐标与所依据数据逐项一致，改 spec 可重绘；
③ 交付物同时含可编辑源文件（SVG）与合规导出件（PNG/PDF）。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、可能的 `data` 内嵌表、
  `output_contract`、材料文件路径。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（CSV/TSV/JSON/MD/PDF）由 `/input` 下自动发现。**必须先读实际
文件内容，禁止仅凭文件名或领域标签脑补组名、均值、误差、n 或单位。**
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，含题目 `output_contract` 全部字段
（原样回填，缺值给 null/[]），并增补本包溯源强化字段：`case_id`、
`status`、`primary_outputs`、`editable_source_files`、`export_files`、
`provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、
`errors`、`degradations`、`change_log`、`runtime`。字段语义与图面语法见
`references/plot-grammar.md` 与 `references/contract-checklist.md`。

`evidence_map` 每条必须含 `locator`（file+row/column 或 anchor）与逐字
`quote`；缺任一者，validate 报错。数组为空时必须在 uncertainty 说明原因，
不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。任何阶段都不等收尾才写文件；
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做
增量改进**。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取**：`python scripts/main.py extract --input /input --work /app/work`。
   发现材料并抽取表/文本，写 `/app/work/evidence_map.json` 与
   `/app/work/figure_spec.json`（组别、均值、误差、n、单位、图例项，
   每条带 locator + 逐字 quote）。随后读实际文本核对方向与单位。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --work /app/work`，
   逐条过 §5 清单，修复实体/方向/图例不一致，补 limits，置 status。

一键管线（推荐给 Agent 首次调用，失败不阻断后续）：
`python scripts/main.py auto --input /input --out /app/output --work /app/work`。

## 5. 证据溯源规范（本包侧重点）

- `evidence_map` 每条含 `claim_kind`（group_label/mean_value/error_value/
  sample_size/unit/axis_label/title/significance/error_type）——比单层
  「entity」更细，每个数值结论可独立复核。
- `status` 五态：`confirmed` / `inferred` / `pending_human` / `conflict` /
  `not_reported`。`not_reported` 用于显式负向核验「无 n / 无单位」。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG `data-evidence-id`/
  `data-source-ref`，图元与证据机器可复核；`basis="ocr"` 时 sources 标
  「OCR，需人工复核」。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或
  not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**：走通「材料→图稿→导出」；柱高=均值、误差线=来源误差、
方向与来源一致；不出现材料中不存在的组名/数值/单位/n/显著性；原始重复
计数用样本 SD（ddof=1）；图例/坐标/标注与数据表逐项一致；
provenance/evidence_map 每条可定位可复核。

**使用增益（25）**：改 spec 重跑 render 可重绘；SVG 分层可编辑；
change_log 如实记录人工修改与返工。

**创新增益（15）**：文字/表格→实体关系清单的抽取方法可说明（§5）；
数据表驱动图例重绘（legend 与 series 同源）；validate 真实运行。

**可靠体验（10）**：按本文可独立完成一次出图；重复运行稳定产出；
缺数据/缺字体/导出失败如实标注，不编造。

**生态贡献（10）**：说明、依赖（仅标准库）、路径、边界齐全；模板/配色/
图面语法/导出预设可复用；沉淀可分享案例，不预写正式答案。

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 pdftotext 提取，sources 标「无文本层，需人工」。
- 缺字体/渲染器 → PNG 用内置位图栅格化（非 ASCII 占位符）、PDF 用
  Helvetica（CJK 降级为 `?`），写 degradations + uncertainty，不伪造。
- 渲染/导出失败 → 保留 SVG，export_files 记 failed+reason，
  status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库：

- `python scripts/main.py scaffold|extract|render|export|validate|merge|auto`
- `python scripts/main.py --help`
- `python -B scripts/selftest.py`

实现见 `scripts/core_impl.py`；数据模型与图面语法见
`references/plot-grammar.md`；契约与清单见 `references/contract-checklist.md`。
