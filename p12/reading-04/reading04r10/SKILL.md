---
name: sci-multi-doc-compare
description: 多文档比较与整合 Skill：围绕同一研究问题的多篇论文，先逐篇抽取统一字段（source_document_id + paragraph_id + 逐字 quote），再做两级对齐、六维可比性判定（task/metric/units/material/pollutant/budget）与冲突归因，产出可复核比较矩阵。当需要把多篇论文落到同一套字段定义上做逐格对照、方法矩阵或证据卡片时使用。
version: 1.0.0
---

# sci-multi-doc-compare：多文档比较与整合

## 1. 角色与何时使用
本 Skill 把同一研究问题下的多篇论文对齐到统一字段，产出可逐格对照、可回溯证据、可复核的比较矩阵与方法矩阵，重点解决四个问题：
- 对得齐：所有论文落到同一套字段定义（见 references/field_dictionary.md）。
- 填得准：每个单元格记录值 + 单位 + 数据集/指标口径 + 来源定位，不串文、不混口径。
- 说得清：结论一致或冲突时归因到 task/metric/units/material/pollutant/budget 维度。
- 查得回：每个取值带 source_document_id + paragraph_id + 逐字 quote，可抽样复算。
适用：多篇论文对比表、方法矩阵、结论冲突提示、跨文档证据卡片、主题整合报告。
不适用：单篇论文摘要（不满足多文档比较）；不读取原文就生成结论的泛化问答。

## 2. 输入契约
- 固定输入：`/input/case.json`（含 case_id 与 output_contract）、`/input/task.md`、`/input/comparison-workorder.json`（工作单：文档清单与比较维度）；科研材料（PDF/文本/图片）在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- case.json 缺 output_contract 时缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本用相对路径调用：`python3 -B scripts/main.py --input /input --output /app/output --work /app/work scaffold`。
- 以工作单为准取得 source_document_id；缺工作单时按 corpus 文件名生成 id 并在 degradation 中标注。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层至少包含：
- `case_id`（字符串）、`status`（`ok | partial | insufficient_evidence | input_error`，诚实标注）；
- case.json `output_contract` 的**全部字段**（原样键名，缺值 `null`，未知字段保留）；
- `comparison_matrix`（统一字段 × 文档的矩阵：field_defs / documents / rows，每格为证据单元格）；
- `comparability`（六维判定 + 合成门控：是否允许定量合成）、`conflicts`（冲突列表 + 候选归因）；
- `sources`（每项 locator + 逐字 quote）、`uncertainty`（`not_reported`/`conflicts`/`low_confidence`）、`pending_human`、`errors`、`degradations`、`limitations`、`runtime`、`change_log`。
除 result.json 外产出 `report.md`（人类可读摘要）与 `comparison_matrix.json`（可编辑矩阵）；result.json 为硬性必需。
关键结论、数值、字段取值必须能回到材料逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 partial result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `main.py scaffold` 写 result.json 骨架 + manifest.json + 每篇 document_record 模板 |
| 1 逐篇抽取 | 3–8 min | ≤24 | PDF + 骨架 | 填 `/app/work/document_record_<id>.json`（字段值 + 证据单元格） |
| 2 对齐与可比 | 8–12 min | ≤30 | records + 字段字典 | `main.py finalize` 生成 comparison_matrix + comparability |
| 3 冲突与定稿 | 12–14.5 min | ≤4 | matrix + task.md | 写冲突归因、契约字段 answer、report.md |
| 4 自检 | 14.5–15 min | — | result.json | `main.py verify` + `scripts/selftest.py`，修正后落盘 |

- 阶段 0：读 case.json / task.md / comparison-workorder.json，识别 corpus，跑 `python3 -B scripts/main.py --input /input --output /app/output --work /app/work scaffold`；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：逐篇读原文（PDF 用 pdf-text-tool 提取文本与段落坐标；扫描件/无语文字层用 pdf-render-tool + ocr-tool，标 `source=ocr`）。每篇填 document_record：`source_document_id`、`paragraph_id` 写入 locator、逐字 `quote`、`value`、`unit`/`dataset`/`metric_spec`。读不出标 `extraction_failed`，原文未报告标 `not_reported`，同一篇内部取值矛盾标 `source_conflict` 并把两个取值都写入 value 列表。
- 阶段 2：跑 `python3 -B scripts/main.py ... finalize`，脚本做两级对齐并判定六维可比性；合成门控禁止混合不同数据集/染料（material 或 pollutant 不可比 → 定量合成 not_allowed）。
- 阶段 3：为每个 `value_mismatch` 冲突写归因（差异来自样本/方法/条件/指标口径，写入 `work/conflict_attributions.json`）；把矩阵与可比性结论汇总写入 output_contract 的 `answer` 字段（每条带来源）；每次落盘前更新 change_log。
- 阶段 4：`python3 -B scripts/main.py ... verify` 退出码必须 0；再跑 `python3 -B scripts/selftest.py`。重复运行结果一致（确定性对齐，无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、comparison_matrix、comparability、conflicts、sources、uncertainty、change_log（调用与易用）。
- [ ] 所有论文落到同一套字段定义，矩阵逐格对齐，无单篇摘要冒充比较（对得齐 / 任务完成度）。
- [ ] 每个 reported 单元格含 value + source_document_id + paragraph_id(locator) + 逐字 quote，单位/数据集/指标口径随值记录（填得准 / 可核验性）。
- [ ] 六维可比性（task/metric/units/material/pollutant/budget）全部判定；material/pollutant 不同时不混池（说得清）。
- [ ] 冲突项逐条记录两项取值并给出候选归因；结论方向与强度未被误读（完整性）。
- [ ] sources 每项含 locator + quote；uncertainty 三数组齐全；pending_human 列出人工接管点（可核验性）。
- [ ] 未报告不编造；缺软件/缺数据写 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各降级为合法结果（异常处理）。
- [ ] 交付前 `main.py --help`、`main.py verify`、`selftest.py` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略
- 缺 corpus 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造字段与数值。
- 坏 JSON / 坏编码：捕获记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常不留空产物：骨架在阶段 0 已落盘，异常只做增量标注。

## 7. 字段字典与可比性规则
- 字段字典：`references/field_dictionary.md`（26 字段 × 6 组 × 取值规则）；脚本内嵌同构 JSON（core_impl.FIELD_DEFS），二者必须一致。
- 可比性与合成门控：`references/comparability_rules.md`（六维判定、两级对齐、不混池规则、冲突归因）。
- 中间表示：逐篇 `document_record_<id>.json`（第 1 级）→ `comparison_matrix.json`（第 2 级），脚本只做确定性对齐与校验，语义抽取由 Agent 完成。
