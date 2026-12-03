---
name: multi-doc-compare
description: 多文档比较与整合 Skill：把同一研究问题下的多篇论文抽取到统一字段定义，输出可逐格对照的比较矩阵、可比性判定与结论一致性/冲突归因，每个取值回到 source_document_id + paragraph_id + 逐字 quote。当需要跨论文对齐字段、判断可比性、解释差异并交付可复核比较结果时使用。
version: 1.0.0
---

# multi-doc-compare：多文档比较与整合

## 1. 角色与何时使用
本 Skill 面向"同一研究问题下的多篇真实论文"，完成共同字段抽取、方法与条件对齐、结论一致性判断和冲突归因，交付可逐格对照且可复核的比较矩阵。适用于阅读题中的跨论文对齐、比较、核验与整合任务。核心不变式：**每个单元格的取值来自且仅来自它标注的那篇论文，单位/数据集/指标口径随值记录，差异结论能回到原文位置复算**。
不适用：单篇论文摘要（不构成多文档比较）；不需要回到原文证据的泛化问答。

## 2. 输入契约
- 运行时输入固定在 `/input/`：`case.json`（含 `case_id` 与 `output_contract`）、`task.md`（本次任务说明）、`comparison-workorder.json`（比对工单：研究问题、文档清单、可比性维度）；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，**不假设固定文件名或键名**；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别；`source_document_id` 与 `paragraph_id` 以实际输入为准，不以标签或文件名臆测内容。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`（含 `result.json`）。
- `case.json` 可能缺 `output_contract`：此时缺省契约字段为 `answer`；所有未知键不删除、不改名、缺值给 `null`/`[]`。
- 脚本一律用相对路径调用（见 §7）。单文件 >2MB 跳过并记录到 `degradations`。

## 3. 输出契约
- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`（字符串）、`status`（`ok | partial | insufficient_evidence | input_error`，诚实标注）；
  - `research_question`（比对问题）与 `comparison`（统一字段定义 + 比较矩阵 + 可比性判定 + 一致性判定 + 合成门控）；
  - `case.json` `output_contract` 的**全部字段**（原样键名，缺值 `null`/`[]`，未知字段保留）；
  - `sources`（数组，每项含 `source_document_id`、`paragraph_id`、`locator`、`quote`，可加 `page`/`type`）；
  - `uncertainty`（`not_reported` / `conflicts` / `low_confidence` 三个数组）、`pending_human`、`limitations`、`errors`、`degradations`；
  - `change_log`（每次落盘追加一条 `{time, content, reason}`）与 `runtime`（`{started_at, seconds, model_requests}`）。
- `comparison.matrix.rows` 每行对应一篇论文，含 `source_document_id` 与 `cells`；每个 `cell` 为 `{value, unit, metric_definition, evidence, status}`，`evidence` 必含 `locator` + 逐字 `quote`；未报告的格子标 `status=not_reported`，冲突标 `source_conflict`，读不出标 `extraction_failed`。
- 除 `result.json` 外产出 `report.md`（人类可读复核报告）与 `comparison_matrix.csv`（UTF-8-SIG 长表：文档 × 字段 × 值 × 单位 × 口径 × 定位 × 引用）。
- **合成门控**：定量合成前必须先判定 `task/metric/units/material/pollutant/budget` 六个维度的可比性；不可比或未报告的条目保留原样，**严禁混池不可比数据集或染料**。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 `result.json` partial 骨架，之后只做增量改进，任何阶段异常都不许留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | `/input` 全部文件 | 运行 `python3 scripts/main.py bootstrap --input /input --output /app/output --work /app/work`，写 result.json 骨架 + `/app/work/manifest.json` |
| 1 抽取 | 3–12 min | ≤24 | PDF + 骨架 | 逐篇用 pdf-text-tool 取文本与坐标块；扫描件用 pdf-render-tool + ocr-tool，标 `source=ocr`；填 `comparison.documents` 与 `full_text` 逐段定位 |
| 2 对齐填表 | 12–14.5 min | ≤34 | 初稿 + task.md | 按统一字段字典逐篇填 `matrix.rows[].cells`，回填 evidence map，判可比性与一致性，写 `report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | 运行 `python3 scripts/main.py verify` 自检并修正，最后 `finalize` 落盘 |

- 阶段 0：读 case.json / comparison-workorder.json / task.md，识别 PDF；坏 JSON 时脚本自动降级为 `input_error` 并仍写合法骨架。
- 阶段 1：逐页取文本与坐标块，还原多栏阅读顺序，分离页眉页脚；`source_document_id` 优先取 workorder 指定的 id，否则用文件名去扩展名并保证唯一。
- 阶段 2：`field_definitions` 已在骨架中预填（见 references/field-dictionary.md），逐字段填值；每条结论回填 locator + quote；冲突两项都记录并标 `source_conflict`。
- 阶段 3：`python3 scripts/main.py verify --input /input --output /app/output`，退出码非 0 时修复后重跑；每次落盘前更新 `change_log`。

## 5. 自检清单（逐条勾选，对应评分维度）
- [ ] result.json 存在且为合法 JSON，含 case_id、status、全部 output_contract 字段、sources、uncertainty、change_log（调用与易用）。
- [ ] 覆盖字段组：对象、材料、目标物、数据来源、方法、条件、指标、单位、口径、预算、结论、局限（填得准/完整性）。
- [ ] 每个单元格取值只来自其标注论文，单位/口径随值记录（填得准）。
- [ ] 六维可比性（task/metric/units/material/pollutant/budget）逐项判定，不可比/未报告保留原样（对得齐）。
- [ ] 结论一致性 verdict 明确，冲突归因到样本/方法/条件/指标（说得清）。
- [ ] 每个关键值都有 locator + 逐字 quote，可复算抽样核对（查得回）。
- [ ] 未报告不编造；缺软件/缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入、PDF 解析失败、图表无法读取、多版本同一论文六类场景各有降级处置（异常处理）。
- [ ] 交付前 `python3 scripts/main.py --help`、`selftest.py`、`verify`、`finalize` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略
- 缺材料或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；加密 PDF、无文字层扫描件、图片型表格、乱码字体分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）。
- 缺软件（如 OCR 不可用）：标 `missing_software`，用 pdf-text-tool 可用部分，诚实降级 `partial`。
- 同一论文多版本（预印本/期刊版）：合并为一条记录，`sources` 保留两个版本定位，`degradations` 注明合并。
- 结论矛盾且无法归因：写入 `consistency.conflicts` 与 `pending_human`，不强行择一。
- 写盘失败：降级为最小合法产物（至少 `case_id + status + limitations`），不让进程崩溃。

## 7. 最小调用示例（示意，非正式案例结果）
```bash
# Step 0（前 3 分钟）：落盘骨架
python3 scripts/main.py bootstrap --input /input --output /app/output --work /app/work
# Step 1–2：Agent 按本 Skill 增量写回 result.json（每次 append change_log）
# Step 3：自检与定稿
python3 scripts/main.py verify --input /input --output /app/output
python3 scripts/main.py finalize --input /input --output /app/output --work /app/work
# 提交前离线自检（synthetic 输入，不访问网络）
python3 scripts/selftest.py
```
字段字典与可比性规则见 `references/field-dictionary.md`；逐条勾选清单与失败处置见 `references/checklist.md`。
