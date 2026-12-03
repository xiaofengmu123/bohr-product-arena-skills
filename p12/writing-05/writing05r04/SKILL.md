---
name: discussion-drafting
description: >
  从研究记录与"来源状态明确"的讨论提纲起草科研论文讨论正文：把研究事实、待核实问题、
  未来建议三类内容分流处理，预防冗余防御性表达——不把提纲里的待核实假设写成研究缺陷、
  不加材料不支持的空洞退让、不削弱有依据的发现；同时保留设计边界、阴性结果与真实限制。
  产出符合指定文体与字数的完整可编辑讨论正文，来源核对与运行记录由执行器留档，正文不附
  来源表或自评表。
version: 1.0.0
---

# 讨论起草（防御性表达预防）

## 1. 角色与何时使用

本 Skill 把 Agent 约束为"边界清楚的讨论起草引擎"：只在给定材料（研究记录、来源状态明确的
讨论提纲、文体与字数要求）内取事实，按证据力度陈述，把"事实 / 待核实问题 / 未来建议"分开
成稿。核心问题：提纲里一句待核实的"会不会还有别的因素"，不能被写成研究已经存在的缺陷；
没有资料支持的退让，不能让有依据的发现变得含糊。

- **何时使用**：`/input/case.json` 的任务属于科研写作中"讨论/结论正文起草"，材料含研究记录
  与讨论提纲，交付物是完整讨论正文时触发。
- **不使用**：纯文献检索、无材料凭空写作、只做问答、非讨论类写作。
- **相对基础 Agent 的增益**：认知状态三分（事实/待核实/未来）、防御性表达自动审计、
  证据溯源（locator + 逐字 quote）、诚实的 limitations/uncertainty 显式化、干净可编辑正文。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务说明、`output_contract`、材料清单与约束）与
  `/input/task.md`（题面与评分约定）。
- 材料按题面提供，可能在 `/input/` 或 `/input/materials/`；PDF 用 `pdftotext` 真实解析，
  图片表格用 OCR/渲染，**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终正文与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录用相对路径 `scripts/main.py` 调用，路径参数命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认
  `deliverable`、`format`、`word_count`、`fact_source_map`、`version_limits`；未知键不删不改名，缺失值 null；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每条被正文引用的 claim 的来源（locator + 逐字 quote + 认知状态）；
- `fact_source_map`：claim_id → locator/quote/认知状态（供复核，正文不另附）；
- `uncertainty` / `pending_human`：未确认、冲突、未报告、需人工确认项；
- `change_log`：每次改动的 ts/step/note；`errors`/`degradations`：失败与降级留痕。

最终正文写 `/app/output/discussion.md`：**完整可编辑的讨论正文，干净无内联标记，不附来源表或
自评表**。起草期在 `/app/work/draft_traced.md` 用 `[S:claim_id]` 挂溯源，收口时脚本去除标记。
完整 schema 见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟必须先落盘 result.json 骨架与证据索引，之后只做增量改进；任何阶段不得编造。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/evidence_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial/insufficient_evidence）。空输入自动降级 `insufficient_evidence`，坏 JSON 记 `input_error`。

- **Step 1 材料索引与认知三分**（3–15 分钟，约 10–20 次请求）
  逐材料抽取关键断言写入 `evidence_index.json` 的 `claims`（**每条含 claim_id、epistemic_status、
  locator、逐字 quote**），并把提纲条目按来源状态记入 `outline_items`。认知状态六选一：
  `fact_established`（研究事实）、`fact_reported`（设计边界/阴性结果/真实限制）、
  `unverified_question`（待核实问题）、`future_direction`（未来建议）、`not_reported`（未报告）、
  `conflict`（冲突）。quote 必须是材料原文字串，取不到标 `[无法解析]`。冲突记 `conflicts`，缺口记 `gaps`。

- **Step 2 起草讨论**（15–30 分钟，约 15–25 次请求）
  按文体、语气、人称、语言与字数范围写 `/app/work/draft_traced.md`；每个事实性句子挂
  `[S:claim_id]`。遵循三条起草规则：
  ① 研究事实平实陈述，动词强度与证据一致（明确结论用"表明/证实"，初步证据用"初步表明/提示"，
  相关不写因果）；② 待核实问题保持为开放问题（"是否/会不会/有待…"），不得写成缺陷；
  ③ 未来建议写为"后续可…/值得进一步…"，不得写成当前不足。真实限制与阴性结果按材料保留。
  缺项标 `[待确认]`，不硬填。

- **Step 3 审计与一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py audit --draft /app/work/draft_traced.md --index /app/work/evidence_index.json --work /app/work`，
  再执行 `python3 scripts/main.py check --draft /app/work/draft_traced.md --index /app/work/evidence_index.json --result /app/output/result.json --work /app/work`。
  审计报告按 error/warn/info 分级：error（待核实/未报告/未来写成缺陷、悬空标记、claim 缺
  locator/quote）必须修；warn（无来源退让、发现被过度削弱、待核实未以问题呈现）逐条复核。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  修订后执行 `python3 scripts/main.py finalize --draft /app/work/draft_traced.md --index /app/work/evidence_index.json --result /app/output/result.json --output /app/output --work /app/work`：
  去除内联标记产出干净 `discussion.md`，回填 sources/fact_source_map/uncertainty/version_limits，
  诚实判定 status（无 error、无遗留缺口且正文已产出才 `complete`）；再手工补 `pending_human`，
  执行 `python3 scripts/selftest.py`（退出码 0）后交付。留 5–10 分钟余量。

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] discussion.md 是完整可编辑讨论正文，不是提纲、写作建议或素材堆叠（R4）
- [ ] 每句事实性断言可回溯：数值/单位/样本量/显著性/结论在 evidence_index 有 locator + 逐字 quote（R3）
- [ ] 无"待核实→缺陷"错配：`unverified_question`/`not_reported`/`future_direction` 未写成具体缺陷（R1）
- [ ] 无凭空退让：每个限定词（可能/尚不清楚/样本量有限/未能排除）有来源或改为 not_reported（R1）
- [ ] 有依据的发现未被过度削弱，动词强度与材料一致；相关不写因果（R2/R3）
- [ ] 设计边界、阴性结果、真实限制已保留；未报告信息未编造成缺陷（R2）
- [ ] 摘要与正文、正文与图注、方法与步骤无未说明冲突；冲突并列各方并标待确认
- [ ] 字数在指定范围，文体/语气/人称/语言符合要求（R4）
- [ ] 正文干净：无 `[S:]` 内联标记、无来源表/自评表；来源核对写入 result.json（R4/S）
- [ ] audit/check/finalize 报告已合并回 result.json，change_log 完整留痕，status 诚实（S）

完整清单与处置动作见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略（缺什么标什么，绝不编造）

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名/标签补写。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 未报告信息：写"未评估/未报告"，**禁止**写成具体缺陷；计入 `uncertainty`。
- 缺图注 / 材料超长 / 格式不认识：按可用部分产出 partial，写 limitations。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空 / 坏 JSON / 坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + evidence_index.json） |
| `scripts/main.py audit` | Step 3 证据溯源 + 防御性表达审计（error/warn/info） |
| `scripts/main.py check` | Step 3 字数/章节/遗留标记一致性检查 |
| `scripts/main.py finalize` | Step 4 去除内联标记、产出 discussion.md、合并报告、判定 status |
| `scripts/main.py merge` | 幂等合并 audit/check/finalize 报告回 result.json |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
