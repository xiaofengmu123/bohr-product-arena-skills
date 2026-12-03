# 数据约定与 Schema（Terminology Conventions）

本文件是 `scripts/` 校验逻辑所依据的唯一 schema 来源。所有 `/app/output/` 产物
必须符合本文约定；结构检查通过不等于学术核验通过，学术核验依赖逐字 quote 与 locator。

## 0. 总原则

1. **不编造**：每个术语的中文、英文、定义、使用边界、别名都须能指回材料中的
   locator + 逐字 quote。取不到就进入 `pending.json`，写明原因，不凑数量。
2. **可回溯**：`terms.json → evidence.json → sources.json` 三层双向可查；
   每条 evidence 有 `source_id`，每条 source 有 `locator_base` 与 `read_scope`。
3. **单源真相**：`result.json` 把 output_contract 的每个字段以同名顶层键**内嵌**，
   同时仍写同名独立文件到 `/app/output/`；两者内容一致，`result.json` 附 `*__meta`
   记录 path/sha256/present。
4. **状态诚实**：`collected` 只表示"整理者已收录"，与"评审状态"分离；
   `unread/missing/access_failed` 不得被当作已读证据。

## 1. result.json（Harness 主结果）

顶层键 = `case_id` + output_contract 全部字段 + 固定附加字段。缺省契约见下：

```json
{
  "case_id": "<来自 case.json 的 id/case_id，缺省用文件名>",
  "status": "complete|partial|insufficient_evidence|input_error|failed",
  "terms":    { "<T01>": { ... } },
  "pending":  [ { ... } ],
  "sources":  { "<SRC01>": { ... } },
  "evidence": { "<E01>": { ... } },
  "changes":  [ { ... } ],
  "run_log":  { ... },
  "summary":  "# markdown 文本 ...",
  "terms__meta":    { "file": "terms.json",    "path": "...", "present": true, "sha256": "..." },
  "pending__meta":  { ... }, "sources__meta": { ... }, "evidence__meta": { ... },
  "changes__meta":  { ... }, "run_log__meta": { ... }, "summary__meta": { ... },
  "uncertainty": [ { "field": "...", "issue": "..." } ],
  "pending_human": [ { "pending_index": 0, "zh": "...", "reason": "...", "next_action": "..." } ],
  "change_log": [ { "ts": "ISO8601", "step": "init|evidence|merge|change:...", "note": "..." } ]
}
```

- 每个契约字段都有对应 `<field>__meta`：`file/path/present/sha256/read_error`。
- `uncertainty`：所有冲突、缺失、无法解析、待核项的清单。
- `pending_human`：来自 `pending.json` 与 `run_log.unfinished` 的待人工项。
- `change_log`：从骨架到成稿的每次改动留痕（ts/step/note），由骨架 + `run_log.steps`
  + `changes.json` 合成，不允许为空。
- `status` 判定（由 `merge` 自动回填）：
  - `complete`：七个产物齐全 + 无证据/一致性错误 + `run_log.unfinished` 为空；
  - `partial`：产物齐全但存在错误或 `unfinished` 非空，或有缺项但已如实标注；
  - `insufficient_evidence` / `input_error`：输入级降级，merge 仅在输入可解析且
    产物真实齐全时才允许升为 complete，其余情况保留骨架判定。
  - 存在 `pending` 条目**不**导致降级——待补证是合法结论，不能为凑数量编造。

## 2. terms.json（术语表，对象，键=稳定 term_id）

```json
{
  "T01": {
    "term_id": "T01",
    "zh": "比表面积",
    "en": "specific surface area",
    "sub_domain": "孔结构表征",
    "definition_zh": "……",
    "definition_en": "……",
    "usage_boundary": "……",
    "aliases_zh": ["比表面"],
    "aliases_en": ["SSA", "BET surface area"],
    "evidence_ids": ["E01", "E03"],
    "status": "collected",
    "review_status": "pending_review"
  }
}
```

- 必填：`term_id, zh, en, sub_domain, definition_zh, usage_boundary, evidence_ids, status`。
- `status ∈ {collected, revised, deprecated}`；`review_status ∈ {pending_review, verified, revised, rejected}`，缺省 `pending_review`。
- 一个 `collected` 术语至少要有 **1 条** `concept_match ∈ {match, partial}` 且 quote+locator 非空的证据；否则必须移入 `pending.json`。
- 稳定 ID 一旦分配不因排序/增删而变；修订保留原 ID，改值写 `changes.json`。

## 3. evidence.json（证据，对象，键=evidence_id）

```json
{
  "E01": {
    "evidence_id": "E01",
    "source_id": "SRC03",
    "term_ids": ["T01"],
    "quote": "材料原文字串（逐字）",
    "locator": "source-cards/SRC03.md#L12-L14",
    "read_scope": "abstract;methods",
    "concept_match": "match",
    "note": ""
  }
}
```

- `quote` 必须是材料原文字串，取不到标 `[无法解析]`（此时 `concept_match` 不得为 `match`）。
- `locator` 建议 `<相对路径>#L起-L止` 或 `<相对路径>#段号`。
- `concept_match ∈ {match, partial, concept_mismatch}`；`concept_mismatch` 只能用于说明"不对应"，不能支撑收录。
- `source_id` 指向 `sources.json`，且该来源 `status` 必须为 `read` 才能作 `match/partial` 证据。

## 4. sources.json（来源，对象，键=source_id）

```json
{
  "SRC01": {
    "source_id": "SRC01",
    "type": "paper",
    "title": "……",
    "authors": "……",
    "year": 2026,
    "journal": "……",
    "doi": null,
    "locator_base": "source-cards/SRC01.md",
    "read_scope": "abstract",
    "status": "read"
  }
}
```

- `status ∈ {read, unread, missing, access_failed}`；未提供记为 `missing`，已有未读 `unread`，访问失败 `access_failed`。
- DOI/卷期取不到写 `null`/`unknown`，禁止杜撰；取不到全文仅用给定元数据引用。
- 来源卡与 `sources.json` 是同一份材料的阅读版与结构化版，**不能重复计数**。

## 5. pending.json（待补证表，数组）

```json
[
  {
    "pending_id": "P01",
    "zh": "……", "en": "……",
    "sub_domain": "……",
    "reason": "insufficient_evidence",
    "detail": "……",
    "related_term_ids": [],
    "next_action": "……"
  }
]
```

- `reason ∈ {insufficient_evidence, concept_mismatch, access_failed, missing_source, conflicting}`。
- `detail` 必填（说明为什么不能收录），`next_action` 给出补证路径。

## 6. changes.json（修改记录，数组）

```json
[
  {
    "change_id": "CH01",
    "term_id": "T03",
    "action": "merge",
    "before": { "term_ids": ["T03", "T07"], "note": "……" },
    "after":  { "term_id": "T03", "zh": "……", "en": "……" },
    "merged_from": ["T03", "T07"],
    "reason": "……",
    "evidence_ids": ["E05"],
    "timestamp": "ISO8601"
  }
]
```

- `action ∈ {add, revise, merge, deprecate, rename}`；`merge` 必填 `merged_from`（记录合并去向）。
- 不能因访问受限而编造引文或**静默删除**条目：删除必须 `deprecate` 并保留 before。

## 7. run-log.json（运行记录，对象）

```json
{
  "case_id": "……",
  "started_at": "ISO8601", "finished_at": "ISO8601",
  "steps": [ { "ts": "ISO8601", "step": "evidence", "note": "……", "action": "……" } ],
  "tools_used": ["scripts/main.py", "pdftotext"],
  "unfinished": ["……"],
  "notes": ["……"]
}
```

- `unfinished`：超时/缺材料/未完成部分，必须显式写出。

## 8. summary.md（摘要，Markdown）

至少含段落：适用范围、建表结果（数量与覆盖）、待补证、修改记录、局限、核验状态。
脚本 `check` 会校验「适用范围/核验/待补证」三个关键词存在。

## 9. 材料索引（/app/work/material_index.json，工作产物）

Step 0 骨架落盘，Step 1 逐材料回填 `claims`（每条含 locator + 逐字 quote）与
`citations`，并记录 `conflicts/gaps`。它是 evidence 校验的对照底稿。

## 10. 相对路径约定

- 所有本地路径相对于相应 `case.json` 所在目录；来源卡路径用 `source-cards/...`。
- 脚本以相对路径 `scripts/main.py` 调用，缺省 `--input /input --output /app/output --work /app/work`。
- 脚本仅用 Python 标准库；`main.py < 30KB`，共享实现拆到 `core_impl.py`。
