# 结构约定与数据 schema（Conventions & Schema）

本文定义 `app/output/` 下各产物的字段与取值。字段名尽量与题面示范结构一致；未知字段
不删不改，按原样保留。所有 JSON 用 UTF-8 写盘。

## 1. result.json（Harness 契约）

顶层键 = `case_id` + output_contract 全部字段（以 `/input/case.json` 的 `output_contract`
为准；未定义时默认回填 `terms/pending/sources/evidence/changes/run_log/summary` 七个键，值
为对象占位）+ 固定附加字段：

| 键 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 来自 case.json 的 `id`/`case_id`，缺省用输入目录名 |
| `status` | string | `complete`/`partial`/`insufficient_evidence`/`input_error`/`failed` |
| `deliverables` | object | 每个 output_contract 字段 → `{path, produced}` |
| `sources` | array | 术语↔证据↔来源关联汇总，每项含 term_id/evidence_id/source_id |
| `uncertainty` | array | 无法确认项：`{type, id, detail?}` |
| `pending_human` | array | 需人工确认项：`{item, reason}` |
| `change_log` | array | `{ts, step, note}`，从 init 骨架到 merge 的每次改动 |
| `errors` | array | 读取/解析错误，不阻断进程 |
| `degradations` | array | 降级记录：缺软件、超限、无法解析的文件 |
| `runtime` | object | `started_at`/`mode`/`seconds`/`merged_at` |

`status` 与实际完成度一致：无悬空、无缺 trace、待补证齐 reason 且 deliverables 齐备才
`complete`；有缺项 `partial`；无材料 `insufficient_evidence`；坏输入 `input_error`。

## 2. terms.json（术语表，数组）

| 字段 | 类型 | 必需 | 说明 |
|-|-|-|-|
| `term_id` | string | 是 | 稳定 ID，跨版本不变；建议 `T-` + 内容哈希前 10 位 |
| `zh` | string | 是 | 规范中文表达 |
| `en` | string | 是 | 规范英文表达 |
| `subfield` | string | 是 | 子方向/细分领域 |
| `definition_zh` | string | 是 | 简要中文定义 |
| `definition_en` | string | 否 | 简要英文定义，无则 `null` |
| `usage_boundary` | string | 是 | 使用边界/适用条件；确无边界写 `[未明确]` |
| `aliases` | array | 否 | 别名/缩写/同义表达，缺省 `[]` |
| `evidence_ids` | array | 是 | 指向 evidence.json 的 `evidence_id`，至少一项 |
| `status` | string | 是 | `collected`（整理者收录）；评审状态另设 `review_status` |
| `review_status` | string | 否 | `pending_review`/`approved`/`revised`，与 status 分开记录 |
| `origin` | string | 否 | `existing`/`new`/`merged`，区分已有、补证与新增 |

稳定 ID 由内容（中英文词形）哈希生成，保证同一词形两次运行得到同一 ID；合并条目保留
原 ID 并在 `changes.json` 记录 `merge_into` 去向，不静默删除。

## 3. pending.json（待补证表，数组，可为空）

| 字段 | 类型 | 必需 | 说明 |
|-|-|-|-|
| `pending_id` | string | 是 | 待补证条目稳定 ID，建议 `P-` 前缀 |
| `candidate_zh` | string | 是 | 候选中文词形 |
| `candidate_en` | string | 否 | 候选英文词形，未知写 `null` |
| `reason` | string | 是 | 无法确认的原因（中英对应存疑/仅一处/无学术来源/冲突等） |
| `evidence_ids` | array | 否 | 已有但不足以确认的证据 |
| `related_term_id` | string | 否 | 关联的正式术语 ID（若有） |
| `suggestion` | string | 否 | 补证建议（下一步找什么证据） |

## 4. sources.json（来源与文献，数组）

| 字段 | 类型 | 必需 | 说明 |
|-|-|-|-|
| `source_id` | string | 是 | 稳定来源 ID，建议 `S-` 前缀 |
| `type` | string | 否 | `journal_article`/`book`/`standard`/`other` |
| `authors` | string | 否 | 作者，缺失写 `unknown` |
| `title` | string | 是 | 题名（材料给定原样，不杜撰） |
| `year` | int/string | 否 | 出版年，缺失写 `unknown` |
| `journal` | string | 否 | 期刊，缺失写 `unknown` |
| `doi` | string | 否 | 仅在材料给出时填写，禁止杜撰；缺写 `unknown` |
| `language` | string | 是 | `zh`/`en`/`zh-en` |
| `reading_status` | string | 是 | `read`/`unread`/`missing`/`access_failed`/`concept_mismatch` |
| `actual_reading_range` | string | 是 | 实际阅读范围（如"摘要+结果部分第 3 节"） |

来源卡与 `sources.json` 是同一材料的阅读版与结构化版，**不得重复计数**。`concept_mismatch`
仅当概念确实不对应时使用，不用于普通缺源。

## 5. evidence.json（逐条证据，数组）

| 字段 | 类型 | 必需 | 说明 |
|-|-|-|-|
| `evidence_id` | string | 是 | 稳定证据 ID，建议 `E-` 前缀 |
| `source_id` | string | 是 | 指向 sources.json |
| `locator` | string | 是 | 具体位置，如 `source-cards/pore.md#第3段` 或 `existing-library.json#12` |
| `quote` | string | 是 | 逐字短引文，来自材料原文字串；取不到标 `[无法解析]` |
| `term_ids` | array | 是 | 被该证据支撑的术语 ID |
| `scope` | string | 否 | 证据支撑的字段：`zh`/`en`/`definition`/`boundary`/`alias` |

quote 必须是材料中真实存在的原文；仅用材料提供的短摘录与位置，不得凭记忆补写。

## 6. changes.json（变化记录，数组，维护/归并时使用）

| 字段 | 类型 | 必需 | 说明 |
|-|-|-|-|
| `change_id` | string | 是 | 变化记录 ID，建议 `C-` 前缀 |
| `term_id` | string | 是 | 被修改术语的稳定 ID |
| `field` | string | 是 | 修改字段名（`zh`/`en`/`definition_zh`/`usage_boundary`/`aliases`/`status`） |
| `before` | any | 是 | 修改前值（可能为 `null`） |
| `after` | any | 是 | 修改后值 |
| `reason` | string | 是 | 修改依据 |
| `request_ref` | string | 否 | 关联 change-requests.json 的请求 ID |
| `merge_into` | string | 否 | 重复词形归并时，写被并入的 term_id |

## 7. run-log.json（运行与维护记录）

| 字段 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 案例 ID |
| `started_at`/`finished_at` | string | 执行时间戳 |
| `input_manifest` | array | 公开输入的清单与 SHA-256 |
| `steps` | array | 执行步骤与每步产物 |
| `tools` | array | 实际使用的工具（如 pdftotext/OCR） |
| `execution_conditions` | object | 模型、工具、预算、网络条件（离线） |
| `raw_output_ref` | string | 原始输出备份路径 |
| `unfinished` | array | 未完成部分及原因 |

## 8. summary.md（可读摘要）

包含：适用范围声明、收录数量、待补证数量、修订/归并概览、缺口与限制、复核说明。保留
Markdown 层级，供人工快速复核。

## 9. 三种业务模式的产物差异

| 模式 | terms.json | changes.json | pending.json |
|-|-|-|-|
| audit（C01） | 整理后术语表，标注 `origin` | 每处修订/补证 | 存疑条目 |
| build（C02） | 新建术语表，`origin=new` | 通常为空数组 | 存疑条目 |
| maintain（C03） | 新版本表，保留稳定 ID | 逐项变更与归并去向 | 无法补证项 |
