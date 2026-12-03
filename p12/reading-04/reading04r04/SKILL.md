---
name: sci-multidoc-compare
description: 多文档科研比较与整合 Skill：把同一研究问题下的多篇论文对齐到同一套共同字段定义，产出可逐格复核的比较矩阵、方法与条件对齐、结论一致性与冲突归因，并以 source_document_id + paragraph_id + 逐字 quote 保留证据链。用于需要比较多篇科研 PDF、核对指标口径、判断结论一致/冲突并回溯源文的场景。
version: 1.1.0
---

# sci-multidoc-compare：多文档科研比较与整合

## 1. 角色与何时使用

本 Skill 把同一研究问题下的多篇科研文献落到同一套共同字段定义，输出可逐格对照的比较矩阵、跨文档证据卡片与冲突解释，重点解决四个问题：对得齐、填得准、说得清、查得回。适用于多文档比较、跨论文问答、指标口径核对与证据整合类任务。

不适用：单篇文献摘要（评分要求"单篇摘要不满足多文档比较"）；无需回到原文出处的泛化问答。**硬性规则：不得池化不同数据集或不同染料；不合并不可比的 task/metric/units/material/pollutant/budget。**

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`（案例任务说明）；比较任务书在 `/input/comparison-workorder.json`（可能缺省）；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- **先扫描 `/input` 发现文件**，不假设固定文件名或键名：PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别；单文件 >2MB 跳过并记录。
- 工作目录 `/app/work`（临时）；最终产物与可编辑工件写 `/app/output/`。
- case.json 可能缺 output_contract：此时缺省契约字段为 `answer`；output_contract 的全部键必须原样回填（缺值给 `null`/`[]`），未知键不删除、不改名。
- 脚本一律用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。
- 实际输入与原论文是事实依据，不依据错误领域标签补造数据。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- case.json `output_contract` 的**全部字段**（原样键名，未知字段保留；`answer` 缺省为摘要文本，`comparison_matrix` 为矩阵数组）；
- `comparison`：主产物，含 `question`、`source_documents`、`common_fields`、`matrix`（每行 `source_document_id` + 逐格 `fields`）、`comparability`（六项门控 + 可比池）、`conflicts`、`synthesis`（是否合成及规则）；
- `sources`：数组，每项含 `source_document_id` + `locator` + `paragraph_id` + 逐字 `quote` + `field`；
- `uncertainty`：`not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`、`limitations`、`errors`、`degradations`、`runtime`、`change_log`。

除 result.json 外，compare.py 会产出 `report.md`（人类可读摘要）与 `comparison_matrix.json`（可编辑矩阵）。每个单元格的取值必须携带单位、数据集/指标口径与证据定位；冲突信息双方都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `scripts/bootstrap.py` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 逐篇抽取 | 3–9 min | ≤30 | 各 PDF + workorder + 字段字典 | 每篇写 `/app/work/extractions/<source_document_id>.json` |
| 2 对齐与比较 | 9–13 min | ≤22 | extractions + 骨架 | `scripts/compare.py` 产矩阵、可比性、冲突、uncertainty |
| 3 定稿 | 13–15 min | ≤6 | result.json | `scripts/selftest.py` 核验并修正，最后落盘 |

- 阶段 0：读 case.json、task.md、comparison-workorder.json，识别 PDF 与材料，运行 bootstrap；坏 JSON / 空输入自动降级为 `input_error` / `insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页提取文本与坐标块；扫描件/无文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。逐篇抽取共同字段并写 extractions JSON，cell 格式为 `{"value","unit","quote","locator","paragraph_id","direction","strength"}`；`locator` 写页码/区块，`paragraph_id` 写段落定位，二者至少其一。
- 阶段 2：运行 `scripts/compare.py`，对齐共同字段、逐格判证据状态、按六项门控分池、检测池内结论方向冲突并给归因候选。
- 阶段 3：`python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；布局与分组确定性，重复运行结果一致。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、comparison、sources、uncertainty、pending_human、limitations、change_log（调用与易用）。
- [ ] 共同字段覆盖对象/数据/方法/条件/指标/结论/局限七组，且六项门控 task/metric/units/material/pollutant/budget 逐篇有值或缺省明确（填得全）。
- [ ] 每个矩阵单元格取值来自它标注的那篇论文，单位/数据集/口径随值记录，结论方向与强度未被误读（填得准）。
- [ ] 未做定量综合前先做可比性判定；不可比池、单篇池、未报告条件全部保留，不池化不同数据集/染料（对得齐、说得清）。
- [ ] 每格能回到 source_document_id + locator + paragraph_id + 逐字 quote，他人可复算（查得回）。
- [ ] 冲突双方都记录并标 source_conflict，且给差异归因候选（样本/方法/条件/指标）（说得清）。
- [ ] 证据状态四态齐全：reported / not_reported / low_confidence / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺 workorder、单篇文档四种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `scripts/bootstrap.py --help`、`compare.py --help`、`selftest.py --help` 与 `selftest.py --selftest` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

- 无 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 只有一篇文档或无可比池：标 `single_document`/`noncomparable_pool`，不产出跨文档定量合成结论。
- 结论方向冲突且自动归因无候选：写入 `pending_human`，请人工核对，不强行归因。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 复用与维护

字段字典见 `references/field-dictionary.md`，逐条核验清单见 `references/checklist.md`。新论文加入时只需新增 extractions 文件并重跑 compare.py，无需重做全表；脚本仅依赖 Python 标准库，Python 3.8+ 可用。
