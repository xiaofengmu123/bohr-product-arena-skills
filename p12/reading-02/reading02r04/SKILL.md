---
name: sci-chart-reading
description: 科研图表解析 Skill：坐标轴类型与刻度标定、单位量级识别、曲线/散点/误差线/显著性标记/比例尺/子图编号的结构化提取、像素到数据坐标换算、表格结构还原、逐字证据溯源（locator+quote）与诚实降级。当需要把科研图表（每例给定的原图与全部原表）读成可复核、带单位与精度的结构化结果时使用。
version: 1.0.0
---

# sci-chart-reading：科研图表解析

## 1. 角色与何时使用
本 Skill 把一张或一组科研图表解析为可复核的结构化结果：坐标轴类型（线性/对数/双轴）、刻度起点与间隔、单位量级（不把 mV 当 V、不把对数轴当线性轴）、曲线与数据点、误差线语义、显著性标记、比例尺、子图编号，以及原表行列归属。输出带单位、精度与误差范围的数据，并保留像素→数据坐标的标定路径与逐字证据。

适用：读得准/提得全/讲得清/交得出 的图表解析任务——曲线图数据提取、光谱峰解析、统计图表（柱/箱线/误差线/显著性）、显微图比例尺换算、多子图关联、表格结构化。
不适用：无需回到原图证据的泛化问答；要求判定物质组成或医学诊断的过度推理（只按图中可读证据输出，超出部分标 `not_reported` 或 `pending_human`）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`（本次案例任务说明）；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名：PDF 按魔数 `%PDF-` 识别，图片按 PNG `\x89PNG` / JPEG `\xff\xd8\xff` 识别；其余按 `.json/.md/.txt/.csv/.tsv` 识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 必做对象遵循题面“输入修订 v2”：每例给定 **1 张原图片 + 全部原表**；未提供像素的其他图注只在 `uncertainty.not_reported` 列缺口，不构造、不当作隐藏补做任务。
- 脚本一律用相对路径调用（相对本 Skill 根目录，即 `/skills/weekly-skill`）：
  `python3 -B scripts/main.py --input /input --output /app/output --work /app/work`

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层至少包含：
- `case_id`：字符串（原样保留）；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- `case.json` 的 `output_contract` **全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；缺省字段为 `answer`；
- `figures`：结构化图表数组（主产物，见 `references/fields.md` 的字段定义）；
- `tables`：结构化表格数组；
- `sources`：数组，每项含 `locator`（页码/区块/子图，如 `p3.fig1.panela.xaxis`）与 `quote`（逐字原文），可加 `page`/`type`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：数组，列需人工接管的位置；
- `change_log`：数组，按时间记录每次落盘与改动；
- `errors` / `degradations` / `limitations` / `runtime`。

除 result.json 外可产出 `report.md`（人类可读摘要）、`figures/*.csv`（每条曲线的数字化数据）、`calibration/*.json`（每个轴的标定参数）等可编辑产物；`result.json` 为硬性必需。

关键结论、数值、坐标轴、单位、误差线、显著性标记、比例尺必须能指回原图具体位置与读取依据。证据分级用四态标在字段后缀：`direct_read`（图中/OCR/文字层直接可读）｜`inferred`（合理推断）｜`not_reported`（未报告）｜`extraction_failed`（读取失败）。冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `scripts/main.py` 写 `/app/output/result.json` 骨架 + `/app/work/manifest.json` |
| 1 发现与渲染 | 3–9 min | ≤18 | 骨架 + PDF/图片 | 用 pdf-render-tool 渲染页、ocr-tool 读坐标轴/图例/文字层，确定每案例的 1 张原图与全部原表 |
| 2 标定与提取 | 9–14 min | ≤34 | 渲染图 + 初稿 | `scripts/chartparse.py` 做像素→数据标定与数字化、表格结构化、逐字段填 figures/tables 与 evidence |
| 3 定稿 | 14–15 min | — | result.json | `scripts/main.py --verify` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别材料，运行 `python3 -B scripts/main.py`；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：渲染图先确定坐标系与子图面板；OCR 坐标轴刻度、轴标签、单位、图例与显著性标记；原表优先用 pdf-text-tool 文字层，扫描件/图片表用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：用 `chartparse.py` 的 `calibrate`/`digitize` 做标定；单位量级经 `parse` 前缀解析；每条结论回填 locator+quote。
- 阶段 3：`python3 -B scripts/main.py --verify --input /input/case.json --output /app/output/result.json`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性标定，无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且合法；含 case_id、status、全部 output_contract 字段、figures/tables、sources、uncertainty、pending_human、change_log（调用与易用性）。
- [ ] 坐标轴读得准：scale（linear/log10/log2/unknown）、刻度起点与间隔、单位量级均有 `direct_read`/`inferred` 标注，无 mV→V、对数→线性错读（结果正确性）。
- [ ] 曲线/数据点/误差线/峰位/显著性标记/比例尺/子图编号按 `fields.md` 字段完整还原，不把非数据元素当数据（结果完整性）。
- [ ] 像素→数据标定参数与每轴 anchor（像素+刻度值）写入 calibration 与 evidence，读取路径可复现（结果可核验性）。
- [ ] 趋势/统计结论标 `direct_read`/`inferred`，区分图中直接可读、合理推断、无法确定（讲得清）。
- [ ] 每个数值或结论有 locator + 逐字 quote；冲突来源都记录并标 `source_conflict`（可核验性）。
- [ ] 四态齐全：direct_read / inferred / not_reported / extraction_failed 均有对应说明（完整性）。
- [ ] 未报告内容不编造；缺软件/缺像素写 `limitations` 与 `pending_human`，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/main.py --help`、`chartparse.py --help`、`selftest.py` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略
- 缺原图或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造坐标轴与数值。
- 坏 JSON / 坏编码：捕获记入 `errors`/`degradations`，继续处理其余材料；文本单文件 >2MB 跳过并记录。
- 图被裁剪/坐标刻度缺失/图例缺失/单位不明/过曝/曲线重叠：分别标 `limitations`（`cropped`/`no_ticks`/`no_legend`/`unknown_unit`/`overexposed`/`overlapping_curves`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。
