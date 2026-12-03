# 中间表示与结果契约（Conventions）

本文定义本 Skill 的结构化中间产物与 `/app/output/result.json` 的完整 schema，供 Agent 逐字段
填写、脚本逐字段校验、评审逐字段复核。

## 1. result.json（最终产物）

顶层键 = `case_id` + case.json 的 `output_contract` 全部字段 + 下列统一外层字段。未知键不删
不改名，缺失值给 `null`/`[]`。

| 键 | 类型 | 必填 | 说明 |
|-|-|-|-|
| `case_id` | string | 是 | 取 case.json 的 `id`/`case_id`，缺省用文件名/目录名，再退 `unknown` |
| `status` | string | 是 | `complete \| partial \| insufficient_evidence \| input_error \| failed` |
| `result` | string\|null | 是 | 本轮主响应文本，或交付文件路径（主产物） |
| `evidence` | array | 是 | 每项 `{claim_id, locator, quote, support}` |
| `uncertainties` | array | 是 | 与 `uncertainty` 内容一致，满足题目统一外层字段 |
| `uncertainty` | array | 是 | 无法确认/冲突/缺失/需人工确认项（canonical） |
| `sources` | array | 是 | 本轮使用的材料与版本，如 `["source.txt@v1", "evidence.json"]` |
| `pending_human` | array | 是 | 需人工决策项 |
| `change_log` | array | 是 | 每次改动 `{ts, step, note}` |
| `errors` | array | 否 | 脚本/解析失败记录 |
| `degradations` | array | 否 | 降级记录（缺工具/超限/坏编码） |
| `runtime` | object | 否 | `{started_at}` 等运行信息 |

`status` 语义：

- `complete`：无阻断项、主产物已产出、判定与交付齐备。
- `partial`：已产出部分且无编造，但有缺项/冲突/未确认。
- `insufficient_evidence`：无 case、无 task、无材料，无法开始。
- `input_error`：输入坏 JSON/坏编码且无法解析出任务。
- `failed`：脚本或流程失败，仅保留骨架与错误记录。

`evidence` 项的 `quote` 必须是请求、历史或材料中的**逐字原文**，取不到写 `[无法解析]`，
不得凭常识补写。

## 2. boundary_model.json（轮次边界模型）

| 字段 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 与 result.json 一致 |
| `turn_id` | int | 本轮序号（0 表示待填/首轮） |
| `turn_label` | string | `current`，表示只处理当前轮 |
| `request` | string | 本轮用户请求原文或可定位摘要 |
| `request_locator` | string | 请求在输入/历史中的定位，如 `request:3` |
| `history_length` | int | 本案例已有历史轮数 |
| `attachments` | array | 本轮附件文件名列表 |
| `action` | string | 见下方取值表 |
| `action_evidence` | object | `{locator, quote}`，动作判定的证据 |
| `objects` | array | 见下方对象结构 |
| `intervention` | object | `{defensive_clean, verbatim_preserve, reason}` |
| `ambiguities` | array | `[{field, question, evidence?}]` |
| `decision` | string | `proceed \| clarify` |
| `decision_evidence` | object | `{locator, quote}`，决策依据 |

`action` 取值：

- `draft`：起草，允许按要求介入防御性表达。
- `revise_clean`：清稿，允许清理无据退让/防御性表达，但保留有来源的结果与限制。
- `faithful_translate`：忠实翻译，保留全部内容与判断，不清理。
- `verbatim_quote`：原样摘录，逐字引用，不改写。
- `judge_only`：仅判断，不产出改写稿。
- `mixed`：同一轮含多种用途交付，逐件分判（配合 delivery_plan）。

`objects[]` 每项：

| 字段 | 说明 |
|-|-|
| `object_id` | 对象文档名/标识，如 `P02`、`draft.txt` |
| `version` | 版本标识，如 `source.txt`、`editor-source-v2.json`、`v1` |
| `scope` | `full`（全文）\| `span`（局部，须给 spans）\| `none`（不修改） |
| `spans` | `scope=span` 时必填，如 `["para1", "sentence1"]` |
| `purpose` | `author_verification \| submission \| editorial_check \| quotation \| judgment` |
| `evidence` | `{locator, quote}`，对象/版本/范围的证据 |

`intervention`：

- `defensive_clean`：`prohibited`（忠实/摘录件禁止）、`allowed`（清稿件）、`required`（明确要求清理）。
- `verbatim_preserve`：`required`（忠实/摘录件）、`not_required`（改稿件）。
- `reason`：一句话说明依据。

**硬规则**：`action ∈ {faithful_translate, verbatim_quote}` 时 `defensive_clean` 只能为
`prohibited` 且 `verbatim_preserve=required`；脚本 `check` 强制执行。

## 3. delivery_plan.json（逐件交付计划）

| 字段 | 说明 |
|-|-|
| `case_id` / `turn_id` | 与 boundary_model 一致 |
| `deliverables[]` | 每项 `{id, kind, source_object, source_version, scope, purpose, evidence, output}` |

`kind` 取值：`faithful_translate`、`verbatim_quote`、`quote`、`clean_draft`、`revise`、
`judgment`。除 `judgment` 外必须给 `source_object / source_version / scope / purpose`。

同一轮可有多条 deliverable：例如修稿答复中"共同作者意见逐字引用（quote）+ 拟入稿正文清理
（clean_draft）"分两条；C03 的"A 核对稿（faithful_translate）+ B 投稿稿（clean_draft）"分两条。
**禁止用单一开关合并不同用途。**

## 4. 证据溯源规范

- `locator` 建议格式：`task.md:12`、`request:3`、`materials/coauthor-note.txt:7`、`history:t2`。
- `quote` 为对应位置的逐字原文（可用截断 `…` 但需保留关键短语）。
- 每个判定字段（action、每个 object、每个 deliverable）都要有 evidence；无证据的判定是"裸判定"，
  脚本记 block 项。
- 冲突并列记录：同一对象两个来源不一致时，两个都写进 `objects`/`evidence`，并在
  `uncertainty` 标 `source_conflict`。

## 5. 与评分维度的对应

| 评分 | 落地位置 |
|-|-|
| R1 动作选对 | `boundary_model.action` + `delivery.kind` |
| R2 对象/版本/范围 | `objects[].object_id/version/scope/spans` |
| R3 内容保真 | `intervention` 一致 + 忠实件不清理 + 改稿件不虚构 |
| R4 交付 | `result.json` 契约完整、主响应真实可读 |
| S 任务流程/边界保护/输入复用/复现记录 | SKILL.md 流程 + check 校验 + change_log + 哈希材料索引 |
