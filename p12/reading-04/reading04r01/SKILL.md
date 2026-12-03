---
name: sci-multi-doc-compare
description: 科研多文档比较与整合 Skill：把同一研究问题下的多篇论文落到统一字段定义，产出可逐格对照的比较矩阵、六维可比性判定、结论一致性判断与冲突归因；每个取值与每条差异结论都绑定 source_document_id + paragraph_id + locator + 逐字 quote 的证据映射。当任务要求比较多篇科研文献（读 comparison-workorder.json）并交付可复核比较结果时使用。
version: 1.0.0
---

# sci-multi-doc-compare：科研多文档比较与整合

## 1. 角色与何时使用
本 Skill 把同一研究问题下的多篇科研文献解析并整合为可复核的**共同字段比较矩阵**。四项核心能力对应评分要点：
1. 对得齐——各论文字段落到同一套字段定义（field_definitions）与取值规则，逐格对照有意义；
2. 填得准——每个单元格标注 source_document_id、单位、数据集、指标口径，随值记录；
3. 说得清——判定结论一致/部分一致/冲突，把差异归因到样本、方法、条件或指标；
4. 查得回——每条取值与每条差异结论绑定 locator + 逐字 quote，他人可按记录复算与抽样核对。

适用：reading 赛道"多文档比较与整合"案例，输入含 `/input/comparison-workorder.json` 或多篇语料文档。不适用：单篇论文摘要（本 Skill 明确拒绝以单篇摘要冒充多文档比较，见降级策略）；无需回到原文证据的泛化问答。

## 2. 输入契约
- 运行时固定输入为 `/input/case.json`（case_id 与 output_contract，可能缺失）与 `/input/task.md`；本 Skill 额外优先读取 `/input/comparison-workorder.json`（任务书：文档清单、比较维度、字段定义、output_contract），缺失时从 case.json/task.md 回退。
- 科研材料（PDF、txt、md、json）在 `/input/` 下，可能在子目录；先扫描 `/input`，不假设固定文件名或键名。PDF 按魔数 `%PDF-` 识别，文本按扩展名与 UTF-8 可解码识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- 脚本一律用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约
- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`（字符串）与 `workorder_id`（有则记录）；
  - `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - case.json/comparison-workorder.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段不删不改名）；
  - `comparison_matrix`：`field_definitions`（统一字段定义+取值规则）+ `rows`（每篇论文一行）+ `comparability`（task/metric/units/material/pollutant/budget 六维可比性）+ `synthesis_decision`（是否允许定量综合、可比子集、排除清单）；
  - `consistency`：`judgments`（direction: consistent/partially_consistent/conflicting/insufficient_evidence + strength + attribution 归因到 sample/method/condition/metric/other）与 `conflicts`；
  - `evidence_map`（证据溯源强化）：按 `字段 × 文档` 粒度，每项含 `value`、`unit`、`metric`、`status`（reported/not_reported/source_conflict/extraction_failed/noncomparable）、`confidence`、`locator`、`paragraph_id`、`quote`（逐字原文）、`normalized_value`、`notes`；
  - `sources`：数组，每项含 `source_document_id`、`locator`、`quote`，可加 `page`/`type`；
  - `uncertainty`：`not_reported` / `conflicts` / `low_confidence` 三个数组；
  - `pending_human`、`limitations`、`errors`、`degradations`、`runtime`、`change_log`。
- 除 result.json 外可产出 `report.md`（人类可读整合摘要）、`comparison_matrix.md`（可编辑表格）、`full_text.md`（各文档按阅读顺序正文）；result.json 为硬性必需。
- 关键结论、数值、差异必须能回到材料逐字片段；冲突信息两侧都记录并标 `source_conflict`；不可比与未报告条件保留，不混池、不拼接不同数据集。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先运行 bootstrap.py 落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `scripts/bootstrap.py` 写 result.json 骨架 + /app/work/manifest.json |
| 1 提取 | 3–11 min | ≤30 | PDF + 骨架 | 逐文档抽取字段值，增量填 evidence_map（locator+quote） |
| 2 对齐与综合 | 11–13.5 min | ≤28 | evidence_map | `scripts/align.py` 生成 comparison_matrix、comparability、synthesis_decision、consistency，写 report.md |
| 3 定稿 | 13.5–15 min | — | result.json | `scripts/selftest.py --verify` 自检并修正，最后落盘 |

- 阶段 0：读 case.json / comparison-workorder.json / task.md，识别语料文档，运行 `python3 -B scripts/bootstrap.py`；case.json 缺失或坏 JSON 时脚本自动降级为 input_error / insufficient_evidence，仍写合法骨架。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页提取文本与坐标，按版面顺序还原正文（多栏不串栏、页眉页脚脚注分离）；扫描件或无语文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。按统一字段字典逐篇抽取，每个取值回填 evidence_map（含 locator+逐字 quote）；未报告写 `not_reported`，冲突写 `source_conflict`，读不出写 `extraction_failed`。
- 阶段 2：运行 `python3 -B scripts/align.py` 做两级对齐——字段归一（单位/口径）+ 条件对齐（数据集版本、样本量、划分方式、基线、评价口径），逐维判定 task/metric/units/material/pollutant/budget 可比性，不可比条件禁止定量综合；产出 conclusion 一致性判断与冲突归因。**单篇摘要不满足多文档比较要求。**
- 阶段 3：`python3 -B scripts/selftest.py --verify --output /app/output/result.json`，退出码非 0 时修复后重跑；交付前 bootstrap/align/selftest 三个脚本各 `--help` 与 `--selftest` 跑一遍退出码 0。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性脚本，无随机成分）。

## 5. 自检清单（对应评分维度，逐条勾选）
- [ ] result.json 合法 JSON，含 case_id、status、workorder_id、全部 output_contract 字段、comparison_matrix、consistency、evidence_map、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 所有语料文档均进入比较矩阵，不存在以单篇摘要冒充比较（任务完成度）。
- [ ] 每个单元格标注 source_document_id，单位/数据集/指标口径随值记录（结果正确性）。
- [ ] 覆盖字段组：对象、数据、方法、条件、指标、结论、局限（完整性）。
- [ ] evidence_map 每条有 locator + paragraph_id + 逐字 quote，可抽样核对（可核验性）。
- [ ] 六维可比性（task/metric/units/material/pollutant/budget）逐维判定，不可比不混池（方法与条件对齐）。
- [ ] 一致性结论 direction/strength/attribution 齐备，冲突归因到 sample/method/condition/metric（结论与冲突解释）。
- [ ] 状态五态齐全：reported / not_reported / source_conflict / extraction_failed / noncomparable（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入、同一论文多版本、主题不相关、矛盾无法归因各能降级为合法结果（异常处理）。
- [ ] 交付前 `--help`、`--selftest`、`--verify` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略
- 缺语料或只有单篇文档：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，`synthesis_decision.allowed=false`，不编造字段与数值，并注明"单篇摘要不满足多文档比较"。
- 坏 JSON 或坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 不可比维度或结论矛盾且无法归因：保留原始两侧证据，标 `noncomparable`/`conflict_unattributed`，写 `pending_human`，不强行综合、不混池。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃；骨架已在阶段 0 落盘，异常只做增量标注。
