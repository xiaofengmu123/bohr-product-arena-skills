# result.json 与 evidence_map Schema

本文件定义 `/app/output/result.json` 的完整结构，供撰写、脚本校验与人工复核统一参考。
所有字段语义如下；未知键不删不改名，缺值给 `null`/`[]`。

## 1. 顶层字段

| 字段 | 类型 | 必需 | 说明 |
|-|-|-|-|
| `case_id` | string | 是 | 来自 `/input/case.json` 的 `id`/`case_id`/`caseId`，缺省用输入目录名 |
| `status` | string | 是 | `complete | partial | insufficient_evidence | input_error | failed` |
| `result` | object | 是 | 主产物，见下 |
| `evidence` | object | 是 | 证据映射，见下 |
| `uncertainties` | array | 是 | 未确认/冲突/缺失/需人工确认项 |
| `sources` | array | 是 | 材料来源（path/role/sha256/status） |
| `change_log` | array | 是 | 每次改动 `{ts, step, note}` |
| `errors` | array | 是 | 运行错误（不伪造，如实记录） |
| `degradations` | array | 是 | 降级说明（缺数据/缺软件/坏编码） |
| output_contract 其余键 | any | 按题面 | 原样回填，缺值 `null`，不删不改名 |

## 2. `result`（主产物）

```json
{
  "text": "完整修订讨论正文（干净可编辑 Markdown，不带内联标记）",
  "revision_notes": "主要改动说明及材料依据，每处改动内联 [R:rev_id]",
  "format": "markdown"
}
```

- `text`：**可编辑完整正文**，不是提纲/建议/素材堆叠；数值、单位、样本量、图注、
  引用格式保留原稿结构。
- `revision_notes`：让作者知道"哪里改了、为什么改"，逐条对应 `evidence.revisions` 的 `rev_id`。

## 3. `evidence`（证据映射，证据溯源强化核心）

```json
{
  "schema_version": "1.1.0",
  "map": [
    {
      "claim_id": "S01",
      "kind": "number|limitation|negative_result|comparison|recommendation|fact",
      "locator": "materials/study_record.md#p3",
      "quote": "逐字原文（必须来自材料原文字串）",
      "strength": "reported|inferred",
      "action": "keep|rephrase|remove"
    }
  ],
  "revisions": [
    {
      "rev_id": "R01",
      "locator": "materials/manuscript.md#p4",
      "original_quote": "改前逐字原文",
      "revised_text": "改后文本；decision=remove 时写删除标记说明",
      "category": "unsupported_doubt|overclaim_retract|vague_hedge|supported_limit|negative_result|faithful_translation|out_of_scope|kept|rephrase",
      "decision": "keep|rephrase|remove|add_limit",
      "basis_kind": "reported|not_reported|conflict|inferred",
      "basis_locator": "依据所在材料位置",
      "basis_quote": "依据逐字原文（not_reported 时留空并由 rationale 说明）",
      "rationale": "为什么这样改，判定依据"
    }
  ],
  "verification": {}
}
```

### 3.1 `basis_kind` 语义

| 值 | 含义 | 要求 |
|-|-|-|
| `reported` | 依据为材料原文 | `basis_quote` 必须逐字引用 |
| `not_reported` | 依据为"材料未报告该因素" | `basis_locator` 指向界定范围的材料位置，`rationale` 说明 |
| `conflict` | 材料间冲突 | 并列各方 + 来源，标 `[冲突待确认]` |
| `inferred` | 由材料推断 | `rationale` 写明推断链，不冒充直接证据 |

## 4. `uncertainties` / `sources` / `change_log`

```json
{"uncertainties": [{"id":"U01","kind":"not_reported|conflict|missing|unparsed|pending_human",
                    "detail":"…","resolution":"处理方式或待人工确认"}]}
{"sources": [{"path":"materials/manuscript.md","abspath":"…","role":"manuscript",
              "size":1234,"sha256":"…","status":"parsed","parse_error":null}]}
{"change_log": [{"ts":"2026-12-03T10:00:00+08:00","step":"init|write|evidence|check|merge","note":"…"}]}
```

## 5. 状态判定

- `complete`：result.text 已产出、evidence/check 均通过、无 blocking 类 uncertainty；
- `partial`：已有部分产物但存在缺口/未通过项；
- `insufficient_evidence`：材料缺失或不可解析，不足以产出修订稿；
- `input_error`：输入 JSON 坏、编码坏等无法继续；
- `failed`：脚本或流程失败，如实记录 errors。

状态必须与实际完成度一致，不得虚标 `complete`。
