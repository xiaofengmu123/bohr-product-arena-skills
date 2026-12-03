# 术语库建设 Skill：数据结构与契约约定

本文定义本 Skill 的全部 JSON schema、字段语义与状态取值，供运行 Agent 与评审复核使用。
所有产物写入 `/app/output/`，中间表示写入 `/app/work/`。所有文本 UTF-8 编码。

## 1. 顶层 result.json（必产）

顶层键 = `case_id` + output_contract 全字段 + 固定附加字段。output_contract 以
`/input/case.json` 的 `output_contract` 为准；未定义时默认 7 个字段：
`terms / pending / sources_library / evidence / changes / run_log / summary`。

```json
{
  "case_id": "C02",
  "status": "complete",
  "terms": {"file": "terms.json", "entries": 6, "status": "ok"},
  "pending": {"file": "pending.json", "entries": 1, "status": "ok"},
  "sources_library": {"file": "sources.json", "entries": 8, "status": "ok"},
  "evidence": {"file": "evidence.json", "entries": 9, "status": "ok"},
  "changes": {"file": "changes.json", "entries": 0, "status": "ok"},
  "run_log": {"file": "run-log.json", "entries": 12, "status": "ok"},
  "summary": {"file": "summary.md", "entries": 8, "status": "ok"},
  "sources": [ { "term_id": "T01", "evidence_id": "E01", "source_id": "S01",
                 "locator": "source-cards/S01.md#L3", "quote": "……", "read_status": "read" } ],
  "uncertainty": [ { "id": "U001", "type": "source_conflict", "detail": {}, "status": "open" } ],
  "pending_human": [ { "id": "P001", "type": "missing_full_text", "detail": {} } ],
  "change_log": [ { "ts": "2026-12-04T00:00:00+08:00", "step": "init", "note": "..." } ],
  "errors": [],
  "degradations": []
}
```

字段说明：

- `status` 取值 `complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致：
  证据与契约双过且 7 类产物齐备才可 `complete`；有缺项/悬空/冲突用 `partial`。
- `sources` 是**证据溯源表**（术语 → 证据 → 来源的关联），与磁盘 `sources.json`（来源库）不同；
  来源库在 result.json 中命名为 `sources_library`，避免同名冲突。
- `uncertainty` 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记；
  `pending_human` 是需要人工决断的项；两者都不得为空时虚标 `complete`。
- `errors` 记录读取/解析/写盘失败；`degradations` 记录降级处置（如超限跳过、OCR 失败）。

## 2. 术语表 terms.json

每条术语的稳定 ID 在 C01→C03 全流程保持不变；合并时旧 ID 指向新 ID，不静默删除。

```json
[
  {
    "id": "T01",
    "zh": "比表面积",
    "en": "specific surface area",
    "subfield": "气体吸附",
    "definition": "单位质量样品所具有的总表面积，常用 BET 法测定",
    "usage_boundary": "适用于介孔/微孔材料比表面积的 BET 表征，不用于化学表面积区分",
    "aliases": ["SSA", "BET 比表面积"],
    "evidence_ids": ["E01", "E03"],
    "status": "collected",
    "review_status": "confirmed",
    "change_ref": "CH01"
  }
]
```

- `status`（收录状态）：`collected`（整理者收录）/ `pending`（待补证）/ `merged`（已并入）/ `rejected`（不收录）。
- `review_status`（评审状态，单独记录）：`confirmed / tentative / needs_review / conflict`。
- 每个 `collected` 条目必须至少 1 条 `evidence_ids`；`pending` 条目允许暂时为空。

## 3. 待补证表 pending.json

无法确认的条目进入此表，必须写清原因与后续动作。

```json
[
  {
    "id": "P01",
    "zh": "微孔孔容",
    "en": "micropore volume",
    "reason": "两处来源对测定口径不一致",
    "evidence_ids": [],
    "status": "pending",
    "action": "补证后再决定收录与规范英文"
  }
]
```

## 4. 来源库 sources.json

来源卡与 `sources.json` 是同一材料的阅读版与结构化版，**不重复计数**。

```json
[
  {
    "id": "S01",
    "title": "……",
    "authors": "……",
    "year": 2024,
    "journal": "……",
    "language": "zh",
    "doi": null,
    "url": "https://……",
    "kind": "paper",
    "sha256": "……（有则填）",
    "note": "来源卡已阅读；全文未随包分发"
  }
]
```

- 缺失字段写 `null` / `unknown`，**不得杜撰 DOI、卷期、页码**。
- `kind`：`paper | card | note | dataset`。来源卡与结构化来源同一条目时仅保留一个 ID。

## 5. 证据表 evidence.json

每条证据必须可回溯：真实原文短引文（逐字）+ 具体位置 + 实际阅读范围 + 阅读状态。

```json
[
  {
    "id": "E01",
    "source_id": "S01",
    "term_ids": ["T01"],
    "locator": "source-cards/S01.md#L3",
    "quote": "比表面积是指单位质量样品所具有的总表面积。",
    "context": "BET 法定义段",
    "read_status": "read",
    "read_range": "摘要与第 2 节",
    "note": ""
  }
]
```

- `quote` 必须是材料**原文字串**；取不到标 `[无法解析]`，不凭文件名或领域标签补写。
- `read_status` 固定取值：`read`（已读）/ `unread`（已有未读）/ `access_failed`（访问失败）/
  `missing`（未提供）/ `concept_mismatch`（概念确实不对应）。
- 关键词出现本身不等于有定义；`concept_mismatch` 只在概念确实不对应时使用。

## 6. 变更记录 changes.json（C03 维护）

保留原始版本与稳定 ID，逐条记录合并去向与修改前后值。

```json
[
  {
    "id": "CH01",
    "term_id": "T02",
    "field": "en",
    "before": "specific surface",
    "after": "specific surface area",
    "reason": "与 T01 重复词形，合并为规范表达",
    "request_ref": "CR02",
    "merged_into": "T01",
    "ts": "2026-12-04T00:00:00+08:00"
  }
]
```

## 7. 运行记录 run-log.json 与摘要 summary.md

```json
{
  "case_id": "C02",
  "started_at": "……",
  "ended_at": "……",
  "steps": [ { "ts": "……", "step": "read_brief", "note": "……" } ],
  "tools_used": ["scripts/main.py"],
  "conditions": { "offline": true, "network": false },
  "unfinished": []
}
```

`summary.md` 是给人读的收口摘要：领域范围、收录/待补证/合并计数、逐项问题、未完成部分与理由。
结构检查通过 ≠ 学术核验通过；`summary.md` 末尾必须写明"结构校验状态"与"学术核验状态"分开记录。

## 8. 中间表示（work/，可复核的核心）

本 Skill 的差异化设计：把"计划 → 证据 → 归并"沉淀为三个可复核的结构化中间产物，
评审可独立检查每一步决策，而不是只看到最终表。

- `plan.json`：建表/维护计划。含 `mode`（audit/build/maintain）、`domain`、`quantity_target`、
  `concepts[]`（每个概念候选、待核状态、目标 evidence_ids）、`unresolved[]`。
- `merge_model.json`：归并决策模型。每个 `group` 含 `canonical_id`（保留条目）、
  `merged_ids[]`（并入项）、`justification`（依据）、`before/after`。
- `material_manifest.json`：材料清单。含每文件的相对路径、大小、SHA-256、`kind`、`skipped`。
