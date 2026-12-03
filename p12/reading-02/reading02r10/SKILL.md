---
name: sci-figure-reading
description: 科研图表与表格解析 Skill：以“图元中间表示(FigureIR/TableIR)+逐条证据声明(Claim)”为核心，完成坐标轴类型与单位量级判别、像素→数据坐标标定、曲线/数据点/误差线/峰位/显著性标记还原、表格行列归属、比例尺换算，并把每个结论溯源到 locator+quote。当需要把一张科研原图及全部原表读成带单位与精度的结构化结果并回答题目字段时使用。
version: 1.0.0
---

# sci-figure-reading：科研图表与表格解析

## 1. 角色与何时使用

本 Skill 把一张科研原图及全部原表解析为可复核的结构化结果，围绕四个目标：**读得准**（坐标轴类型线性/对数/双轴、刻度起点与间隔、单位量级，不把 mV 当 V、不把对数轴当线性轴）；**提得全**（曲线、数据点、误差线、峰位/峰强、显著性标记、比例尺、子图编号，不把非数据元素当数据）；**讲得清**（趋势与统计结论区分“图中直接可读 / 合理推断 / 无法确定”）；**交得出**（带单位、精度与误差范围的结构化数据 + 可复核读取路径）。

适用：图表解析、问答、提取、核验、知识结构化。不适用：无需回到原图证据的泛化问答；不替代对图/表科学含义的推理（本题只要求按图元读取，不要求理解科学结论本身）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料（原图、原表、PDF、文本）也在 `/input/` 下，可能在子目录。
- 先运行 `python3 -B scripts/main.py --action discover` 扫描 `/input`，不假设固定文件名/键名；图片按 PNG/JPEG 魔数识别，PDF 按 `%PDF-`，表格按 `.csv/.tsv` 扩展名识别。
- 必做对象：每例给出的 **1 张原图片** + **全部原表**。图注中提到但**未给像素**的其他图，只写入 `uncertainty.not_reported` 列缺口，不构造、不视为隐藏任务补齐。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 工作目录 `/app/work`；最终产物写 `/app/output/`。脚本一律相对路径调用，包根下执行。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串；`status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`）；
- `figure_ir`：本 Skill 核心产物，图元中间表示（坐标轴/刻度/系列/数据点/标记/比例尺），详见 `references/ir_schema.md`；
- `table_irs`：每张原表的中间表示（表头行/数据行/列单位/行列归属）；
- `claims`：逐条证据声明，每项含 `field/value/evidence_class/method/locator/quote/confidence`；
- `sources`：数组，每项含 `locator`（如 `fig1.panel_a.axis_y`）与 `quote`（逐字原文），可加 `page`/`type`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：需人工接管的项；`change_log`：按时间记录每次落盘与改动；`runtime`。

除 result.json 外可产出 `report.md`（人类可读摘要）、`data/*.csv`（系列数据点，用 `core_impl.export_series_csv`）、`structure.json`（IR 的可读副本）等可编辑产物。关键数值、结论、图元必须能回到材料逐字片段；冲突信息两端都记录并标 `source_conflict`，不静默择一。

## 4. 核心方法（与文本版面解析类包的架构差异）

- **图元中间表示**：以“轴/刻度/系列/数据点/标记”为单位建模，而非以版面文本块为单位；坐标标定、系列归并、误差线语义都落在 IR 字段上，可直接导出 CSV。
- **证据声明 Claim**：每个结论都是 `Claim(field, value, evidence_class, method, locator, quote, confidence)`，强制可溯源；`evidence_class` 四态见第 6 节。
- **读数助手脚本**（标准库，可被 Agent 逐条调用）：
  - `python3 -B scripts/core_impl.py classify --ticks 0,10,20,30` 判线性/对数；
  - `python3 -B scripts/core_impl.py calibrate --px 50 --p1 0 --v1 0 --p2 100 --v2 100` 线性像素→数据坐标；
  - `python3 -B scripts/core_impl.py logcal --px 50 --p1 0 --v1 1 --p2 100 --v2 100` 对数轴标定；
  - `python3 -B scripts/core_impl.py unit --unit mV` 单位量级归一化，防 mV 当 V。
- **校验顺序固定**：结构(schema) → 证据(locator+quote) → 完整性(契约字段)，由 `core_impl.validate_result` 强制执行。

## 5. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进，任何中途异常都不许留空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `main.py` 写 result.json 骨架 + work/manifest.json |
| 1 读图 | 3–11 min | ≤30 | 原图 + 骨架 | 判轴类型/刻度/单位，标定，构建 FigureIR 初稿 |
| 2 读表与填字段 | 11–14 min | ≤28 | 原表 + IR + task.md | TableIR、逐字段填契约、Claim+证据、report.md、CSV |
| 3 定稿 | 14–15 min | — | result.json | `selftest.py` + `finalize` 自检并修正，最后落盘 |

- 阶段 0：`python3 -B scripts/main.py --input /input --output /app/output --work /app/work`（=discover+skeleton）。case.json 缺失/坏 JSON 时自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架。
- 阶段 1：图片用 pdf-render-tool/ocr-tool 取像素，Agent 视觉读轴标签/刻度/图例/系列；对每根轴跑 `classify`，对量级存疑的单位跑 `unit`；读到两刻度像素坐标后用 `calibrate`/`logcal` 反推数据点，记录标定锚点进 `figure_ir.panels[].axes[]`。
- 阶段 2：原表用 pdf-text-tool 逐页提取，还原表头行/数据行/列单位；按 `output_contract` 逐字段填值，每条结论回填 locator+quote；未报告写 `not_reported`，冲突写 `source_conflict` 且两端都记录，低置信写 `low_confidence`。
- 阶段 3：`python3 -B scripts/selftest.py` 与 `python3 -B scripts/main.py --action finalize`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性读数与标定，无随机成分）。

## 6. 证据与四态

每个 Claim 的 `evidence_class` 取值：`direct_read`（图中/表中逐字可直接读，必须有 locator+quote）；`inferred`（合理推断，如按刻度标定出的数据点，写明 method）；`not_determined`（材料不足以判断）；`not_reported`（材料未报告）。同一指标两处来源不一致时，两处都写入 `sources`，Claim 标 `source_conflict` 并在 `uncertainty.conflicts` 记录，不择一。

## 7. 自检清单（交付前逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部契约字段、figure_ir、table_irs、sources、uncertainty、change_log（调用与易用）。
- [ ] 轴类型/刻度起点间隔/单位量级已判读，mV 未写成 V、对数轴未写成线性轴（读得准）。
- [ ] 曲线、数据点、误差线、峰位、显著性标记、比例尺、子图编号完整，非数据元素未混入数据（提得全）。
- [ ] 趋势/统计结论标注 direct_read / inferred / not_determined，图中无证据的不写成事实（讲得清）。
- [ ] 数据点带单位与精度，CSV 可导出复现，标定锚点与读取路径可回看（交得出）。
- [ ] 每张表行列归属清晰，列单位齐全；每项数值指回页码与区块（核得回）。
- [ ] 每项 Claim 有 locator+quote；conflicts 两端都记录（可核验性）。
- [ ] 未给像素的其他图注已列入 not_reported，未构造（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三态各降级为合法结果（异常处理）。
- [ ] `selftest.py`、`main.py --help`、`core_impl.py --help`、`finalize` 各跑一遍退出码 0（运行稳定性）。

## 8. 降级策略

- 缺原图/原表或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON/坏编码：捕获记入 `errors`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 无坐标刻度、图被裁剪、图例缺失、单位不明、过曝、曲线重叠：分别标 `limitations`（`no_ticks`/`cropped`/`no_legend`/`unit_unclear`/`overexposed`/`overlap`）与人工接管位置，不猜测补齐。
- 缺软件（OCR 不可用等）：标 `missing_software`，改用可用部分，诚实降级为 `partial`。
- 写盘失败：降级为最小合法产物（至少 case_id+status+limitations），不让进程崩溃。
- 无像素的图注、无文字层的扫描图：列入 `pending_human`，不伪造读取结果。

## 9. 脚本清单

- `scripts/main.py`：发现输入、落盘骨架、定稿校验（discover/skeleton/finalize/auto）。
- `scripts/core_impl.py`：图元 IR 数据模型、读数助手、结果校验、CSV 导出。
- `scripts/selftest.py`：自检脚本，构造空输入/坏 JSON/缺输入三态验证。
- `references/ir_schema.md`：IR 字段定义与 evidence_class 口径。
- `references/checklist.md`：自检清单、降级矩阵、读图错误分类。

## 10. 最小调用示例（示意，非正式案例）

输入 `/input/` 含 `case.json`（`case_id` 与 `output_contract`）、`task.md`、一张 `fig.png` 与一张 `table.csv`。

```bash
cd <skill-root>
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
# 阶段1 读图辅助（示意）
python3 -B scripts/core_impl.py classify --ticks 0,10,20,30   # -> linear
python3 -B scripts/core_impl.py unit --unit mV                # -> 1e-3 V
python3 -B scripts/core_impl.py calibrate --px 60 --p1 0 --v1 0 --p2 100 --v2 10  # -> 6.0
# 阶段2 Agent 填 result.json（figure_ir / table_irs / claims / sources）
# 阶段3 自检与定稿
python3 -B scripts/selftest.py
python3 -B scripts/main.py --action finalize
```

示意 `result.json`（节选，标明为示例）：

```json
{
  "case_id": "example-1",
  "status": "partial",
  "answer": "示例值，非正式结果",
  "figure_ir": { "figure_id": "Fig. 1", "type": "single", "n_panels": 1 },
  "claims": [
    {"field": "answer", "value": null, "evidence_class": "not_reported",
     "method": null, "locator": null, "quote": null, "confidence": "low"}
  ],
  "sources": [],
  "uncertainty": {"not_reported": ["answer"], "conflicts": [], "low_confidence": []}
}
```

> 以上 `result.json` 为示意，标明为示例，不冒充正式案例结果。
