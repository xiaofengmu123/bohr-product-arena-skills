---
name: discussion-drafting
description: >
  从研究记录与讨论提纲起草科研论文讨论正文：对提纲主张做五类分诊（既定发现/待核实问题/未来建议/
  真实限制/冗余防御），预防冗余防御性表达，保留有依据的科学边界与阴性结果，产出不含来源标记、
  可直接编辑的讨论正文。证据溯源与运行记录写入 result.json，正文不附来源表或自评表。适用于
  科研写作中"从材料起草讨论正文/改写讨论"的任务。
version: 1.0.0
---

# 科研讨论起草：主张分诊与防御性表达预防

## 1. 角色与何时使用

本 Skill 把通用模型约束为"分诊式讨论起草器"：只使用给定研究记录与提纲，把每条主张归入既定
发现、待核实问题、未来建议三类（另加真实限制/冗余防御两档边界判定），起草主张有据、边界清楚、
可继续编辑的讨论正文，且不把无据疑虑写成缺陷、不把有据发现写得含糊。

- **何时使用**：`/input/case.json` 的任务属于科研写作的讨论正文起草/改写时触发。
- **不使用**：纯文献检索、无材料凭空写作、非讨论体裁、仅问答。
- **相对基础 Agent 的增益**：主张五类分诊、证据-语气校准、冗余防御性表达检测、正文零标注
  （来源表/自评表不进正文，证据映射与运行记录归入 result.json，由执行器留档）。

## 2. 输入契约

- 运行时读取 `/input/case.json`（案例材料、逐案说明、output_contract、文体与范围要求）与
  `/input/task.md`（题目与评分约定）。
- 材料可能在 `/input/`、`/input/materials/` 子目录或 case.json 内嵌文本字段；PDF 用
  `pdftotext`/渲染/OCR 解析，图片表格用 OCR/渲染，**不凭文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终正文与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）用相对路径 `scripts/main.py`
  调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + case.json `output_contract` 全部字段
+ 固定附加字段（完整 schema 见 `references/conventions.md`）：

- `case_id`：取 case.json 的 `id`/`case_id`/`caseId`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认 `deliverable`、
  `fact_source_map`、`version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每条主张的来源（`claim_id` + `category` + `locator` + 逐字 `quote`）；
- `uncertainty`/`pending_human`：无法确认、冲突、缺失、需人工复核项；
- `change_log`：每次改动的 ts/step/note；`runtime`：运行元数据（含确定性声明）。

主产物为可编辑 Markdown 讨论正文（默认 `/app/output/discussion.md`，名称以契约为准）。
**正文是干净正文**：不出现 `[S:]`/`[C:]` 来源标记、来源表、自评表或证据映射；这些全部写入
result.json 的 `fact_source_map`/`sources`，由执行器留档复核。

## 4. 主张分诊与写作规则（核心，对应 R1/R2/R3）

先把提纲与研究记录中每条主张归入五类，再按处置规则成稿（详见 `references/conventions.md`）：

1. **既定发现（finding）**：记录直接支持的结果/观察 → 以与证据匹配的语气陈述，不追加无据退让；
2. **待核实问题（open_question）**：提纲标"待核实/可能/是否/会不会"且无证据 → **不得写成
   "本研究缺陷"**，改为"值得进一步考察"，或仅在既有证据边界内保留为待核；
3. **未来建议（recommendation）**：提纲中的建议 → 置于未来工作位置，明确是建议而非当前缺陷；
4. **真实限制（limitation）**：有依据的设计边界、阴性结果、已报告限制 → 保留并精确陈述依据；
5. **冗余防御（unsupported_hedge）**：无材料支持的含糊退让 → 删除或降格为带依据的限定。

**铁律**：不得把提纲的待核实疑问升级为"本研究存在该缺陷"；不得给有依据的发现加"可能/不排除"
等无据退让；正文只陈述材料支持的内容，不补写、不杜撰。语气按证据力度校准：明确结果用"表明/
观察到"，初步结果用"提示"，未报告写"未报告/未评估"而非"缺陷"。

## 5. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得
编造数据。**

- **Step 0 骨架落盘（0–3 分钟，约 4–8 次请求）**：读取 case.json、task.md，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，产出
  `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，deliverable 为 null）。空输入自动降级 `insufficient_evidence`，坏 JSON
  降级 `input_error`，均不崩溃。
- **Step 1 材料索引与主张分诊（3–15 分钟，约 10–20 次请求）**：逐材料读全文（PDF/图片/Office
  先解析），抽取每条主张，写回 `material_index.json` 的 `claims`（每条含 `category` + locator
  + 逐字 quote），记录 `conflicts`/`gaps`。quote 必须是材料原文字串，取不到标 `[无法解析]`。
- **Step 2 起草正文（15–30 分钟，约 15–25 次请求）**：按契约的文体与范围，依第 4 节规则写
  `/app/output/discussion.md`；缺项标 `[待确认]`/`[缺失]`，冲突标 `[冲突待确认]`，不硬填；
  **正文不加任何来源标记**。同步把 claims 写回 result.json 的 `sources`/`fact_source_map`。
- **Step 3 复核（30–40 分钟，约 8–12 次请求）**：执行
  `python3 scripts/main.py check --result /app/output/result.json --index /app/work/material_index.json --output /app/output --work /app/work`，
  按报告修正：字数越界、正文误入来源标记、缺 locator/quote、类别与语气冲突、待核标记未登记。
- **Step 4 收口（40–50 分钟，约 5–8 次请求）**：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work` 合并报告，
  回填 sources/uncertainty/version_limits；状态由 partial 提升为 complete 当且仅当正文已产出、
  无错误、无缺口、无正文来源标记；补 pending_human；留 5–10 分钟余量。最终
  `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck` 通过后交付。

（时间为预算示意；原则是"先落盘、再增量、终复核、正文零标注"。）

## 6. 自检清单（逐条对应评分维度，完整版见 `references/checklist.md`）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 正文是完整讨论初稿（非提纲/建议/素材堆叠），文体与字数范围符合契约 `[脚本 check]`
- [ ] 正文不含 `[S:]`/`[C:]` 标记、来源表、自评表；证据映射全部在 result.json `[脚本 check]`
- [ ] 提纲中"待核实/可能/是否"项未写成"本研究缺陷"；无据退让已删除或降格
- [ ] 真实限制与阴性结果被保留；未来建议置于未来工作且未被写成缺陷
- [ ] 每个数值/样本量/边界/阴性结果/限制都有 locator + 逐字 quote，语气与证据一致 `[脚本 check]`
- [ ] 缺项显式标 `[待确认]`/`[缺失]`，冲突标 `[冲突待确认]`，并写入 uncertainty/pending_human
- [ ] 同输入重复运行：脚本侧产物字节一致（设置 `SKILL_RUN_TS`），正文结构固定、内容按同一分诊结果一致 `[脚本 selftest]`

## 7. 降级策略

- 缺 PDF/OCR/Office 解析：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 无证据的提纲疑问：归 `open_question`，不写成缺陷。
- 材料超长/格式不认识：按可用部分产出 partial，status=partial，写入 `uncertainty`/limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 空输入/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + material_index + contract_meta） |
| `scripts/main.py check` | Step 3 契约/字数/正文零标注/证据溯源复核 |
| `scripts/main.py merge` | Step 4 合并复核报告回 result.json |
| `scripts/selftest.py` | 最小夹具自检（全流程/空输入/坏 JSON/确定性），退出码 0 通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema、分诊、语气校准、确定性）、`references/checklist.md`
（清单、评分维度映射与降级）。
