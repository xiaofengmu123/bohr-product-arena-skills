# 术语库数据规范（conventions）

本文件定义本 Skill 的产物结构与证据溯源契约。所有产物写 `/app/output/`，均为合法
JSON（UTF-8）或 Markdown；字段缺失写 `null`/`[]`/`unknown`，禁止杜撰。

## 1. 产物总览

| 文件 | 内容 | 顶层结构 |
|-|-|-|
| `result.json` | 主结果（自包含可核验） | 对象 |
| `terms.json` | 正式术语表 | 数组 |
| `pending.json` | 待补证表（可为空数组） | 数组 |
| `sources.json` | 来源/文献目录 | 数组 |
| `evidence.json` | 逐条文献证据 | 数组 |
| `changes.json` | 修改/维护记录 | 数组 |
| `run-log.json` | 运行记录 | 对象 |
| `summary.md` | 使用说明与运行摘要 | Markdown |

`result.json` 顶层键 = `case_id` + output_contract 全部字段（`terms/pending/sources/
evidence/changes/run_log/summary` 的嵌入内容）+ 固定附加字段：

```json
{
  "case_id": "来自 case.json 的 id/case_id，缺省用文件名",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "deliverables": {"terms": "terms.json", "..." : "..."},
  "terms": [], "pending": [], "sources": [], "evidence": [], "changes": [],
  "run_log": {}, "summary_text": "summary.md 原文",
  "sources_summary": [], "uncertainty": [], "pending_human": [],
  "change_log": [{"ts": "...", "step": "...", "note": "..."}],
  "evidence_report": {}, "check_report": {},
  "errors": [], "degradations": [], "runtime": {"budget_seconds": 900, "budget_requests": 64}
}
```

`status` 必须与实际完成度一致：任何悬空引用、缺 locator/quote、产物缺失、待核标记
未闭环时不得写 `complete`；输入为空写 `insufficient_evidence`；坏 JSON 写 `input_error`。

## 2. 术语条目（terms）

```json
{
  "term_id": "T001（稳定 ID，跨版本不变；合并后保留 tombstone）",
  "zh": "中文规范表达",
  "en": "英文规范表达",
  "subfield": "子方向",
  "definition": "简要含义（一句话，可核验）",
  "usage_boundary": "使用边界（何时用/何时不用/区别于何概念）",
  "aliases": ["同义/缩写/曾用表达"],
  "evidence_ids": ["E001", "E002"],
  "status": "collected | pending | merged | deprecated",
  "review_status": "unreviewed | verified | needs_revision | rejected",
  "merged_into": "T002（仅 status=merged 时存在）",
  "claims": [{"claim_id": "C1", "field": "definition", "evidence_ids": ["E001"],
              "status": "confirmed | inferred | pending", "reason": "可选"}],
  "notes": "可选"
}
```

- `status=collected` 表示整理者收录，评审状态单独记在 `review_status`；两者不可混同。
- `zh`/`en`/`definition`/`usage_boundary` 对 `collected` 术语不得为空或占位符；
  证据不足的条目应 `status=pending` 并转入 `pending.json`。
- `claims` 是可选的更细粒度证据映射：把 zh/en/definition/usage_boundary/alias 分别
  绑定证据。每个 claim 必须有 `field` 与 `evidence_ids`，缺证据时 `status=pending`。

## 3. 证据条目（evidence）

```json
{
  "evidence_id": "E001",
  "source_id": "S01（指向 sources.json）",
  "locator": "source-cards/S01.md#L2-L4（具体到文件+段落/行）",
  "quote": "材料逐字原文，不得改写、不得占位",
  "quote_lang": "zh | en",
  "claim_type": "definition | zh_en | usage_boundary | alias | usage_example",
  "concept_match": "matched | mismatch | unverified",
  "term_ids": ["T001"],
  "notes": "可选"
}
```

硬规则：

- `quote` 必须是材料原文字串；取不到就写 `[无法解析]` 并把条目转入 `pending.json`，
  而不是保留一条无 quote 的 `collected` 证据。
- `locator` 必须能定位；空 locator 与空 quote 都会被 `evidence` 检查判为缺 trace。
- `concept_match=mismatch` 表示“原文确有该词但概念不对应”，与 `missing`（材料未提供）、
  `unread`（已有未读）、`access_failed`（访问失败）区分。这四种状态记在来源/证据的
  阅读字段里（见下），不得混淆。

## 4. 来源条目（sources）

```json
{
  "source_id": "S01",
  "title": "文献标题或来源卡标题",
  "authors": "作者（未知写 unknown）",
  "year": 2020,
  "journal": "期刊/出处（未知写 unknown）",
  "doi": "10.xxxx | unknown（禁止杜撰）",
  "lang": "zh | en",
  "type": "paper | note | source_card | book",
  "reading_scope": "full_text | abstract | excerpt | unread",
  "availability": "provided | missing | unread | access_failed",
  "sha256": "材料哈希（取不到写 null）",
  "locator_base": "source-cards/S01.md（可选）",
  "notes": "可选"
}
```

- `availability` 直接实现题目四态：材料未提供=`missing`，已有未读=`unread`，
  访问失败=`access_failed`，已读且概念对应则通过 `evidence.concept_match=matched` 表达；
  概念确实不对应=`concept_mismatch`。
- 来源卡与 `sources.json` 是同一材料的阅读版与结构化版，**不能重复计数**：同一
  物理文献只建一个 `source_id`，不同入口（如中英文版、同一论文不同入口）作为该
  source 的多个 `locator`/evidence，不拆成两条来源。

## 5. 待补证（pending）

```json
{
  "pending_id": "P001",
  "zh": "中文候选（可为空）",
  "en": "英文候选（可为空）",
  "reason": "missing_evidence | access_failed | concept_mismatch | conflict | duplicate_unresolved | insufficient_context",
  "detail": "无法确认的原因",
  "candidate_term_ids": ["T001（若与正式表关联）"],
  "evidence_hint": "需要补什么证据"
}
```

## 6. 修改记录（changes）

```json
{
  "change_id": "CH001",
  "ts": "ISO 时间戳",
  "term_id": "T001",
  "action": "add | revise | merge | deprecate | status_change",
  "field": "en | definition | status | ...（merge/deprecate 时可为 null）",
  "before": "修改前值",
  "after": "修改后值",
  "merged_into": "T002（仅 merge 时）",
  "reason": "修订依据（须引用 evidence_id）",
  "evidence_ids": ["E001"],
  "operator": "model | human"
}
```

`merge` 必须记录去向与 before/after，被合并的 `term_id` 保留 `status=merged` 并指向
`merged_into`；`deprecate` 不静默删除。

## 7. 运行记录（run-log）

```json
{
  "case_id": "...",
  "started_at": "...", "finished_at": "...",
  "status": "...",
  "steps": [{"step": "init|collect|read_evidence|verify|merge|check", "ts": "...", "note": "..."}],
  "execution": {"model": "unknown", "tools": ["std_python"], "offline": true},
  "unfinished": ["未完成部分说明"]
}
```

## 8. 证据链与核验语义

四层证据链：`term -> claim -> evidence -> source`。核验语义：

- 术语结论（定义/中英对应/边界）必须能走到一条有逐字 quote 的证据；
- 别名/使用示例可降级为 `status=inferred`，但 claim 必须显式声明 reason；
- 关键词出现 ≠ 定义成立：`evidence` 只收录“真正支撑该结论”的片段，纯命中不收录；
- 结构检查通过 ≠ 学术核验通过：`complete` 只表示结构闭环，学术正误仍以 quote 与
  来源为据，不确定处写 `uncertainty`/`pending_human`。
