# 术语库契约与 Schema（Conventions）

本文件定义本 Skill 的输入发现、result.json 结构与 7 个业务产物的字段约定。脚本
`scripts/main.py` 的 evidence/check/merge 按本 schema 校验；Agent 写草稿时须对齐。

## 1. result.json（顶层）

```json
{
  "case_id": "case-C01-xxx",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "deliverables": {
    "terms":   {"field": "terms",   "file": "terms.json",   "type": "json", "required": true, "path": "terms.json",   "count": 7, "produced": true},
    "pending": {"field": "pending", "file": "pending.json", "type": "json", "required": true, "path": "pending.json", "count": 2, "produced": true}
  },
  "sources": [
    {"source_id": "S1", "title": "…", "authors": "…", "year": "…", "doi": "…",
     "file": "source-cards/…", "read_scope": "excerpt", "status": "read"}
  ],
  "uncertainty": [
    {"kind": "evidence_placeholder_quote | term_without_evidence | dangling_evidence_id | …",
     "id": "T1", "detail": "…"}
  ],
  "pending_human": [
    {"kind": "missing_required_product", "products": ["…"], "detail": "…"}
  ],
  "change_log": [{"ts": "2026-12-01T00:00:00Z", "step": "init|read|build|merge", "note": "…"}],
  "errors": [],
  "degradations": [],
  "runtime": {"start_ts": "…", "end_ts": "…", "elapsed_s": 900, "model_requests": 40,
              "tools_used": ["pdftotext"], "unfinished": [], "case_type": "C02"}
}
```

- `deliverables` 是 output_contract 全部字段的产物描述：`path` 为 null 表示未产出，
  `produced=false`；`count` 为 json 数组长度（terms/pending/sources/evidence/changes）。
- 若 `/input/case.json` 显式给出 `output_contract`，以其字段为准并原样保留未知键；
  缺省为 7 个业务产物（见 SKILL.md §3）。
- 固定附加字段 `sources`（来源清单）与业务产物 `sources.json`（来源全量表）不冲突：
  前者是汇总，后者是明细。

## 2. terms.json（术语表）

```json
{
  "schema_version": "1.0.0",
  "domain": "porous materials",
  "sub_domain": "gas adsorption",
  "terms": [
    {
      "term_id": "T001",              // 稳定 ID，维护全程不变
      "zh": "吸附等温线",             // 规范中文
      "en": "adsorption isotherm",    // 规范英文
      "sub_domain": "气体吸附",
      "definition": "在恒定温度下…",   // 简要定义（一句话）
      "usage_boundary": "仅用于物理吸附…",  // 使用边界/适用条件
      "aliases": ["等温吸附线"],        // 别名（可为空数组）
      "evidence_ids": ["E001", "E002"], // 至少一条
      "status": "collected | revised | deprecated | rejected",  // 收录状态
      "review_status": "confirmed | needs_review | rejected",   // 评审状态（与收录状态分开）
      "notes": ""
    }
  ]
}
```

约定：`status=collected` 表示整理者收录；`review_status` 单独记录评审结论。中文/英文/
定义/边界四个字段都必须能经 `evidence_ids` 回溯到 `evidence.json`（定义证据的角色字段
`role` 标 `definition`，英文对应标 `correspondence`，边界标 `boundary`，用法标 `usage`）。

## 3. pending.json（待补证表，可为空）

```json
{
  "pending": [
    {
      "pending_id": "P001",
      "zh": "微孔",
      "en": "micropore",
      "reason": "insufficient_evidence | concept_mismatch | conflicting | missing_source | access_failed",
      "detail": "来源卡未给出可独立判定的孔径边界原文…",
      "related_term_id": null,
      "evidence_refs": []
    }
  ]
}
```

`reason` 必须非空；无法确认的条目进此表并说明原因，绝不硬填或凑数。

## 4. sources.json（来源）

```json
{
  "sources": [
    {
      "source_id": "S001",
      "type": "literature | note | existing_table | source_card",
      "title": "…",
      "authors": "…",
      "year": "…",
      "journal": "…",
      "doi": "unknown",                // 取不到写 "unknown"，不杜撰
      "file_path": "source-cards/…",
      "sha256": "…",
      "read_scope": "full | abstract | excerpt | unread",  // 实际阅读范围
      "status": "read | unread | missing | access_failed | concept_mismatch"
    }
  ]
}
```

- 来源卡与 sources.json 是同一材料的阅读版与结构化版，不重复计数（每份材料一个 source_id）。
- `status` 严格区分：`missing`=未提供、`unread`=已有但未读、`access_failed`=读取失败、
  `concept_mismatch`=概念确实不对应（仅此才算，关键词出现≠成立定义）。

## 5. evidence.json（证据）

```json
{
  "evidence": [
    {
      "evidence_id": "E001",
      "source_id": "S001",
      "locator": "source-cards/src-01.md#L12-L15 | sources.json#/entries/3",
      "quote": "吸附等温线 (adsorption isotherm) 表示在恒定温度下…",  // 逐字原文串
      "context": "讨论低压段吸附行为时…",
      "term_ids": ["T001"],
      "role": "definition | usage | correspondence | boundary"
    }
  ]
}
```

`quote` 必须是材料原文字串；取不到写 `[无法解析]` 并进 `uncertainty`（脚本 evidence 会
把占位 quote 判为 error，除非同时进 uncertainty——实际操作：取不到就不建该证据条目，
改为在 `pending.json` 记原因）。`locator` 为文件内位置（行号/段落/锚点），保证可回查。

## 6. changes.json（变更留痕）

```json
{
  "changes": [
    {
      "change_id": "C001",
      "ts": "2026-12-01T00:00:00Z",
      "step": "merge | revise | add | deprecate",
      "term_id": "T001",
      "before": {"zh": "微孔", "en": "micropore", "definition": "…"},
      "after":  {"zh": "微孔", "en": "micropore", "definition": "孔径 < 2 nm 的孔…"},
      "reason": "按 IUPAC 原文统一孔径边界",
      "evidence_ids": ["E003"]
    }
  ]
}
```

`merge`/`revise`/`deprecate` 必须含 `before` 与 `after`；记录合并去向（新稳定 ID）与
修改前后值，不能静默删除条目。允许人工修订，但保留原始输出与修订记录。

## 7. run-log.json（运行记录）

```json
{
  "case_id": "…",
  "start_ts": "…", "end_ts": "…",
  "steps": [{"ts": "…", "name": "init|read|build|verify|merge", "note": "…"}],
  "tools_used": ["pdftotext", "OCR"],
  "budget": {"seconds": 900, "requests": 64},
  "input_files": ["…"],
  "unfinished": [{"kind": "…", "detail": "…"}]
}
```

未完成部分必须写入 `unfinished`，与 summary.md 的 limitations 一致。

## 8. status 提升规则（merge 自动执行）

| 条件 | status |
|-|-|
| errors 含 write_failed/copy_failed/bad_case_json | failed |
| 输入目录无任何材料 | insufficient_evidence |
| required 产物缺失，或 evidence/check 有 errors | partial |
| 全部 required 产物齐备且无校验 error | complete |

结构检查通过 ≠ 学术核验通过：脚本只查结构/关联，术语是否正确对应须由阅读原文的 Agent
逐条核验，未核验项标 `needs_review`。
