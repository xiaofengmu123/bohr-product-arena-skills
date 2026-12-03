---
name: sci-doc-compare
description: 多文档比较与整合 Skill：把同一研究问题下的多篇科研文献落到统一字段定义，生成可逐格对照的比较矩阵，做方法与条件对齐、结论一致性与冲突归因，并为每个取值保留 source_document_id、paragraph_id 与逐字 quote。用于需要解析多篇论文并交付可复核比较结果的科研阅读任务。
version: 1.1.0
---

# sci-doc-compare：多文档比较与整合

## 1. 角色与何时使用
本 Skill 把同一研究问题下的多篇科研文献（PDF/图片/文本）解析为可复核的比较结果，核心目标四点：**对得齐、填得准、说得清、查得回**。
- 对得齐：不同文献的字段落到同一套字段字典（`references/field-dictionary.md`），逐格对照而非各写各的。
- 填得准：每个单元格取值来自其标注的文献，单位、数据集、指标口径随值记录。
- 说得清：结论一致/部分一致/冲突时，把差异归因到样本、方法、条件或评价指标。
- 查得回：每个取值、每条差异结论回到具体文献的 `source_document_id` + `paragraph_id` + 逐字 quote。

适用：需要比较多篇文献并产出比较表、方法矩阵、证据卡片或整合报告的任务。
不适用：单篇摘要式问答（组织方明确要求多文档比较，单篇摘要不满足）；无需回到原文证据的泛化问答。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`；工作单在 `/input/comparison-workorder.json`（若有）；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- case.json 可能缺 output_contract：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- comparison-workorder.json 可能给出 documents / fields / comparison_dimensions / synthesis 等键；全部原样保留，缺失时用启发式从语料与 task.md 推导，并记入 change_log。
- 脚本一律用相对路径调用，缺省参数指向 `/input`、`/app/output`、`/app/work`。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层至少包含：
- `case_id`：字符串；
- `status`：`ok | partial | insufficient_evidence | input_error`，诚实标注；
- case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
- `comparison_matrix`：统一字段 × 文献的矩阵，每格含 `value` / `unit` / `source_document_id` / `paragraph_id` / `quote` / `status`；
- `comparability`：task / metric / units / material / pollutant / budget 六轴逐轴判定（comparable / noncomparable / unreported / conflict），并给差异归因；
- `conclusions`：一致 / 部分一致 / 冲突的结论整合、方向与归因，含 `synthesis_allowed`；
- `sources`：数组，每项含 `source_document_id`、`paragraph_id`（或 `locator`）与 `quote`（逐字原文）；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`、`errors`、`degradations`、`limitations`、`runtime`、`change_log`。
- 除 result.json 外可产出 `report.md`、`matrix.md`、`evidence_map.json`、`full_text/` 等可编辑产物；result.json 为硬性必需。
- 定量综合（平均值、效应量、跨文献数值结论）**之前必须先过六轴可比性判定**：task/metric/units/material/pollutant/budget 任一轴 noncomparable 或 conflict 时，`synthesis_allowed=false`，不合并数值，只做定性并置并记录原因；不得池化不同数据集或不同染料/材料。
- 冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `python3 -B scripts/bootstrap.py` 写 result.json 骨架 + work/manifest.json |
| 1 逐篇抽取 | 3–9 min | ≤24 | PDF + 工作单 | 逐篇读取，按字段字典抽取，写 work/extracts.jsonl + work/answers.json |
| 2 对齐与可比性 | 9–13 min | ≤34 | extracts.jsonl | `python3 -B scripts/compare.py` 建矩阵、六轴判定、结论整合，写 report.md / matrix.md |
| 3 定稿 | 13–15 min | — | result.json | `python3 -B scripts/selftest.py verify` 自检并修正，最后落盘 |

- 阶段 0：读 case.json、task.md、comparison-workorder.json，识别 PDF 与材料，运行 bootstrap.py；case.json 缺失或坏 JSON 时自动降级为 input_error/insufficient_evidence，仍写合法骨架。manifest.json 为每个语料文件分配稳定 `source_document_id`（doc-01、doc-02…，按路径排序，确定性）。
- 阶段 1：逐篇提取正文（Harness 的 pdf-text-tool；扫描件用 pdf-render-tool + ocr-tool，标 `source=ocr`）。每条抽取写一行 JSONL 到 work/extracts.jsonl：`source_document_id`、`paragraph_id`、`page`、`field`、`value`、`unit`、`quote`、`status`（reported/not_reported/conflict/extraction_failed）、`direction`（conclusion 用）、`notes`。字段名一律用 field-dictionary.md 的规范名；再把 output_contract 各字段的答案写 work/answers.json（contract_key → 值）。
- 阶段 2：compare.py 对齐字段、归一单位与指标口径、做六轴可比性判定、生成比较矩阵与结论整合；任何一格无法填值写 not_reported，冲突写 source_conflict，低置信写 low_confidence。
- 阶段 3：`selftest.py verify` 退出码非 0 时修复后重跑。每次落盘前更新 change_log；重复运行结果一致（固定排序、无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、comparison_matrix、comparability、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 覆盖比较字段组：对象、数据、方法、条件、指标、结论、局限（完整性）。
- [ ] 每格取值来自它标注的文献，单位/数据集/指标口径随值记录，方向与关系强度不误读（正确性）。
- [ ] 每个单元格、每条差异结论都有 source_document_id + paragraph_id + 逐字 quote（可核验性）。
- [ ] 六轴可比性（task/metric/units/material/pollutant/budget）在定量综合前逐一判定；不同数据集/染料不池化（说得清）。
- [ ] 结论一致/部分一致/冲突有方向与归因，冲突来源双方都记录（说得清）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺参数、超大文件（>2MB）四种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `scripts/selftest.py self` 与 `scripts/selftest.py verify` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略
- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造数值与结论。
- 坏 JSON / 坏编码：`utf-8-sig` 优先、`gb18030` 兜底、`latin-1` 最后容错；捕获后记入 `errors`/`degradations`，继续处理其余材料。
- 单文件 >2MB：跳过并记录到 `degradations`，不整体崩溃；PDF 解析失败标 `pdf_failed`。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（encrypted / scanned / image_table / garbled_font）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用可用工具的部分结果，诚实降级为 partial。
- 同一论文多版本：按 source_document_id 去重，冲突版本并置标 source_conflict，不静默择一。
- 结论矛盾且无法归因：记 conflicts 并标 unattributed，不强行合并。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 脚本接口
- `python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`：发现输入、写骨架与 manifest。
- `python3 -B scripts/compare.py --input /input --output /app/output --work /app/work [--extracts PATH] [--answers PATH]`：建矩阵、六轴判定、写 result.json。
- `python3 -B scripts/selftest.py self`：自检，覆盖空输入/坏 JSON/缺参数/超大文件/正常五类场景。
- `python3 -B scripts/selftest.py verify --output /app/output/result.json`：校验 result.json 契约，退出码 0/1。
- 三个脚本均只用 Python 标准库，路径相对，缺省参数指向 /input、/app/output、/app/work。
