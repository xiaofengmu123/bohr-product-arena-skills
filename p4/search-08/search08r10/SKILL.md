---
name: systematic-literature-screening-ledger
description: 系统性文献检索与纳排筛选 Skill（contract-first + append-only ledger 架构）：从研究问题落到可执行检索协议，对固定题录做去重、标题/摘要纳排、双人冲突仲裁与计数闭合审计，逐条输出理由码与逐字证据片段。当需要围绕科研问题检索并筛选文献、保留纳入/排除依据、产出可复跑候选集与可复核流程日志时使用。
version: 1.1.0
---

# 系统性文献检索与纳排筛选（可复跑账本版）

## 1. 角色与何时使用

本 Skill 完成“固定题录上的系统性筛选闭环”：研究问题 → 检索协议 → 去重 →
标题/摘要纳排（理由码 + 逐字证据）→ 双人冲突仲裁 → 审计计数闭合。**何时使用**：
任务要求检索并筛选文献、判断每条纳入/排除并保留依据、去重、处理冲突或生成可复核
流程日志时。**不做**：全文精读质量评价、数据提取、统计分析、论文写作；**绝不**做
实时数据库联网检索或声称全局召回——只处理给定快照题录（本题为固定研究问题 +
九篇真实论文 + 实际查询输入 + 全量记录筛选）。

**架构差异（相对常见单脚本流水线）**：① *contract-first*——先从 case.json 读取真实
`output_contract` 生成骨架，不硬编码 schema；② *append-only ledger*——每步只追加
`/app/work/ledger.jsonl`，中间态从不原地改写，计数闭合从事件而非可变状态推导；
③ *纯函数/IO 分离*——规范化、去重键、证据子串校验、计数闭合均为无副作用函数；
④ *判据规则引擎*——纳入/排除标准写成带 `id` 的结构化规则，判定回指 `rule_ids`，
支持改版后回溯重判。科学判断由模型负责，脚本只负责可复现账本；凡不能确定的一律
标 `uncertain` / `pending_human`，不得编造文献或结论。

## 2. 输入契约

- 运行时原始输入在 `/input/case.json` 与 `/input/task.md`；论文 PDF / 材料按题目给出，
  PDF 用 Harness 的 PDF 文本工具读取，**不要**依据标签或领域名补造内容。
- 先扫描输入目录，不假设固定文件名/键名：`case.json`、`materials/`、`notes.md`、
  `*.csv/tsv/ris/bib/json/jsonl` 都要能识别；单文本文件 >2MB 跳过并记录。
- 从 `case.json` 定位并原样读取 `output_contract`（或 `outputContract` /
  `result_schema` / `result_fields` / `output`）；同时提取 `case_id`、研究问题、
  纳入/排除标准、检索式。`task.md` 用于补充评分维度与运行契约。
- 工作目录 `/app/work`（中间产物），最终产物写 `/app/output/`。
- 若论文以 PDF 给出：用 PDF 工具逐篇抽取标题/摘要，追加到 `/app/work/records.json`
  后重跑 `dedup`，不要让脚本凭空生成记录。

## 3. 输出契约

必须产出 `/app/output/result.json`，内容为：

1. `case_id`（来自 case.json / task.md，缺失写 `"unknown"`）；
2. 题目 `output_contract` 的**全部字段原样回填**：缺值给 `null` 或 `[]`，不改名、不删键；
3. 追加 `status`（`ok | partial | insufficient_evidence | input_error`）、`sources`、
   `uncertainty`、`change_log`；再加 `research_question`、`criteria`、
   `deduplication`（clusters/possible_duplicates/merged/kept/input/method）、
   `screening.records`（每条含 `record_id/title/doi/decision/reason_code/
   evidence_quote/evidence_verified/reviewer_a/reviewer_b/conflict/arbitration/
   needs_human/rule_ids`）、`conflicts`、`audit`（各环节输入/输出条数与闭合标志）、
   `errors`、`degradations`、`pending_human`、`runtime`、`contract_fields`。

可编辑主产物（都在 `/app/output/`）：`screening_table.csv`（逐条判定，utf-8-sig）、
`audit_log.json`（追加式 ledger + 计数）、`protocol.md`。这些为文本/表格，无需 PDF 预览；
若平台另要求 Office/图产物，必须再附真实 PDF/PNG 预览并如实说明。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

严格按序执行，**前 3 分钟内先落盘结果骨架，之后只做增量改进**。每步脚本调用用相对路径
`scripts/main.py <stage>`，默认读 `/input`、写 `/app/output` 与 `/app/work`。

**Step 0 — 骨架（0–3 分钟，必备）**
```
cd /skills/weekly-skill && python3 -B scripts/main.py discover
python3 -B scripts/main.py contract
```
输入：`/input`；输出：`/app/output/result.json`（status=partial 的合法骨架）、
`/app/work/{inventory,contract,backfill}.json`。若脚本失败，立即手工写一版
`result.json` 骨架（含 case_id、status、output_contract 空键、change_log），绝不空手跑分析。

**Step 1 — 提取协议（3–8 分钟）**
读 `inventory.json` 与 `case.json`/`task.md`，确定研究问题、纳入/排除标准，写成带
`id` 的 `criteria_rules` 并写入 `/app/work/judgments.json`（先复制
`judgments_template.json`）的 `criteria_version/criteria_rules`。标准一旦定版即冻结。

**Step 2 — 导入与去重（8–12 分钟）**
```
python3 -B scripts/main.py ingest
python3 -B scripts/main.py dedup
```
读入题录（case.json 内嵌记录 + 各 biblio 文件）→ `records.json`；规范化与去重 →
`normalized.json`、`dedup.json`、`judgments_template.json`。核对去重：同一研究多来源
副本、预印本与正式版按 DOI/规范化标题合并；标题近似（0.85–0.95）只标
`possible_duplicate` 留人工，不自动合并不同研究。

**Step 3 — 逐条纳排（12–50 分钟，占主要请求预算）**
逐条阅读标题/摘要（必要时读 PDF），把判定写入 `/app/work/judgments.json`（先复制
template）：每条给 `decision`、`reason_code`、`evidence_quote`（标题/摘要逐字片段）、
`rule_ids`。仅摘要、语言不符、对象部分重叠等边界情形走 `uncertain`/`needs_human`。
支持双人独立判定（reviewer_a/reviewer_b），分歧写 `conflict` 并仲裁到 `arbitration`，
僵持即留 `uncertain`。

**Step 4 — 冲突仲裁与复核（50–60 分钟）**
检查所有 `conflict.is_conflict=true` 且无仲裁的记录；复核 `exclude` 记录的
evidence_quote 确实指向真实片段；把“不相关”的裸排除补上具体判据码。

**Step 5 — 汇总与自检（60–75 分钟）**
```
python3 -B scripts/main.py screen
python3 -B scripts/main.py audit
python3 -B scripts/main.py finalize
python3 -B scripts/main.py selftest
```
`screen` 校验证据子串与理由码；`audit` 计算计数闭合；`finalize` 合并判定、写最终
`result.json` + 三件可编辑产物；`selftest` 逐项打印 PASS/FAIL。然后把计算出的候选集、
筛选结果、证据记录按 `output_contract` 字段名回填到 `result.json` 对应键（脚本已以
null/[] 占位，缺数据就保持 null/[]，不编造）。若计数不闭合，先修 `judgments.json`
再重跑 `audit`/`finalize`，不改脚本掩盖问题。剩余时间用于增量改进，**不**用于编造数据。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] `result.json` 含 `case_id` 与 output_contract 全部字段（缺值 null/[]）
- [ ] 每条唯一记录都有 decision + reason_code，非 uncertain 有逐字 evidence_quote
- [ ] `screen` 未报 evidence mismatch；证据片段在标题/摘要中可命中
- [ ] 去重仅合并同一研究，且保留 merge_reason；possible_duplicate 未擅自合并
- [ ] `audit`：检索数 − 去重合并数 == 唯一数 == 纳入 + 排除 + 待定（闭合）
- [ ] 冲突均有分类与仲裁记录，僵持条目 `needs_human=true`
- [ ] `selftest` 全部 PASS；重复运行去重与计数一致（确定性）
- [ ] 未编造 DOI/标题/数值/评测分数；示意输出已标注为示例

详细清单见 `references/checklist.md`；理由码字典与判据规则见 `references/criteria_rules.md`。

## 6. 降级策略（不允许编造）

- **缺数据/空输入**：`status=insufficient_evidence`，列出缺口，退出码 0，不抛异常、不示例填充。
- **坏 JSON/坏编码/数据库导出格式不一致**：捕获后写 `errors`/`degradations`，继续处理其余材料。
- **DOI 缺失/摘要为空/仅摘要**：写 `uncertain` 或对应 `ex_*` 码 + `pending_human`，注明 `not_reported`。
- **缺软件**：脚本只用标准库；若脚本不可用，按第 3 节 schema 手工产出 result.json，并在
  `change_log`/`errors` 中说明，不得假装运行成功。
- **标准版本冲突/标注者僵持**：保留两条意见与仲裁依据，标 `source_conflict` 或 `uncertain`。
- **写盘失败**：降级到最小合法 result.json（骨架），不让进程崩溃。
- **所有 status 必须诚实**：材料不足就 `insufficient_evidence`，部分完成就 `partial`。

## 7. 文件清单

```text
SKILL.md                      本文件（用途、契约、流程、自检、降级）
scripts/main.py               薄入口，转发到 core_impl.py（<30KB）
scripts/core_impl.py          阶段机 + 纯函数 + 追加式账本 + 自检
scripts/selftest.py           独立自检入口（PASS/FAIL 逐条打印，退出码 0）
references/checklist.md       逐条可勾选自检清单（对应评分维度）
references/criteria_rules.md  理由码字典与判据规则引擎说明
```
