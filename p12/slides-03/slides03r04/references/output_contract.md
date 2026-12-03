# result.json 输出契约（academic-slides-limitation-aware）

本文件定义 `/app/output/result.json` 的全部字段、取值与诚实性规则。字段只在真实材料可支撑时填充；不可知项留 `null`/`[]` 并在 `limitations` / `pending_human` 登记，禁止以示例填充。

## 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 输入标识；取自 `case.json` 的 `case_id`/`id`/`armiId`，或 `task.md` 的 `challenge_id`；缺省 `unknown_case`。 |
| `status` | string | `ok | partial | insufficient_evidence | input_error | failed`。由 `derive_status()` 按证据/限制推导，不手工写高分。 |
| `sources` | list | 真实输入文件清单，每项 `{rel, path, kind, size_bytes}`；`kind` 见输入契约。 |
| `uncertainty` | list | 每项 `{code, scope, detail}`；记录溢出启发式、页数偏差、字体回退等“数值不硬判”的不确定项。 |
| `pending_human` | list | 每项 `{code, scope, detail}`；记录证据未定位、需人工核对视觉/语义之处。 |
| `limitations` | list | **本版核心**：结构化限制，每项见下。 |
| `errors` | list | 每项 `{code, detail}`；坏 JSON、阶段异常等。 |
| `degradations` | list | 每项 `{code, detail}`；已降级但仍继续处理的项。 |
| `change_log` | list | 每项 `{at, phase, detail, status?}`；幂等去重。 |
| `runtime` | object | `{started_at, finished_at, phase_order}`；实际阶段顺序，不用自述代替证据。 |
| `fabrication_guard` | object | 不编造守卫记录，见下。 |

题目 `output_contract` 的键**原样回填**：不改名、不删未知键、缺值给 `null`/`[]`。规范三字段 `presentation` / `evidence_map` / `render_record` 始终补齐。

## `presentation`

```json
{
  "pptx_path": "/app/output/deck.pptx",
  "pdf_path": "/app/output/deck.pdf",
  "png_paths": ["/app/output/s1.png"],
  "slide_count": 12,
  "page_plan": [
    {"index": 1, "title": "...", "claim": "...", "layout": "Title Slide",
     "notes": "讲稿", "refs": ["fig2", "p3"]}
  ]
}
```

- 可编辑 Office/slide 产物必须同时给出真实渲染的 PDF/PNG 预览；导出失败则路径留 `null` 并在 `limitations` 写 `export_failed`。
- `page_plan` 覆盖封面→正文→结论的主要页类型。

## `evidence_map`（schema = `evidence-map/v3`）

```json
{
  "schema": "evidence-map/v3",
  "pages": [
    {
      "page_index": 1,
      "page_title": "...",
      "claims": [
        {
          "claim_id": "c1",
          "claim": "效率为 23.4%",
          "type": "result",
          "status": "verified",
          "evidence": [
            {
              "locator": {"source": "paper.txt", "page": 3, "line_start": 10, "line_end": 12},
              "quote": "peak efficiency of 23.4%",
              "verbatim": true,
              "confidence": 1.0,
              "matcher": "exact",
              "score": 1.0,
              "disposition": "verified"
            }
          ]
        }
      ]
    }
  ]
}
```

- claim 级：`claim_id / claim / type / status`；evidence 级：`locator / quote / verbatim / confidence / matcher / score / disposition`。
- `disposition` 取值：`verified`（逐字命中）、`weakened`（模糊命中，verbatim=false）、`pending_human`（未命中，quote 置 null）、`not_reported`（材料未报告）。
- `quote` 只取材料原文；未定位到则 `null`，**绝不编造**。

## `render_record`

```json
{
  "source_files": [{"rel": "...", "path": "...", "kind": "...", "sha256": "..."}],
  "template_file": "tpl.pptx",
  "layouts_used": ["slideLayout2.xml"],
  "fonts": [],
  "exports": [{"rel": "pptx", "path": "...", "kind": "pptx", "magic_ok": true}],
  "integrity": {
    "valid": true, "slide_count": 12,
    "slide_layout_map": [{"slide": "slide1.xml", "layout": "slideLayout2.xml",
                          "master": "slideMaster1.xml", "relationship_ok": true,
                          "placeholder_types": ["title", "body"]}],
    "media": [], "themes": [], "master_relationship": "slideMasters/slideMaster1.xml",
    "error": null
  },
  "media": [],
  "checks": [{"check": "master_relationship", "ok": true, "detail": "..."}]
}
```

- `integrity.slide_layout_map` 是母版/版式/占位符继承关系的可复核证据。
- `exports` 记录魔数检查结果与 sha256，供他人复跑逐页核对。

## `limitations`（本版核心，每条结构化）

```json
{
  "code": "missing_template_layout",
  "severity": "blocking | major | minor | info",
  "scope": "global | page:<n> | claim:<id>",
  "detail": "...",
  "remediation": "...",
  "evidence": {"locator": {...}, "quote": "..."},
  "recorded_at": "ISO8601"
}
```

`severity` 语义：

| 值 | 含义 | 对 status 的影响 |
|---|---|---|
| `blocking` | 主产物或关键输入缺失 | 无 pptx 时 `insufficient_evidence`/`partial`，有 pptx 时 `partial` |
| `major` | 产物存在但关键检查未通过（如魔数、版式继承） | 通常 `partial` |
| `minor` | 单页/单项可修复偏差 | 通常仍可 `partial` |
| `info` | 记录性说明（如字体回退） | 不改变 status |

## `fabrication_guard`

```json
{
  "policy": "no_fabrication",
  "checked_at": "ISO8601",
  "empty_contract_fields": ["png_paths"],
  "pending_human_count": 1,
  "limitation_count": 2,
  "unverified_evidence_count": 1
}
```

用于证明：被留空的契约字段、待人工项、限制项均已显式登记，而不是被示例数据填充。该记录不产生任何“分数”或“通过率”等编造指标。

## status 推导规则（诚实性）

`derive_status()` 取最差情形：

1. `errors` 含 `bad_case_json`/`bad_json` → `input_error`；其他错误 → `failed`。
2. 无 `case.json`/`task.md`/材料 → `insufficient_evidence`。
3. 存在 `blocking` limitation 且无 pptx → `partial`（材料齐全时）或 `insufficient_evidence`。
4. 存在未逐字验证证据 → `partial`。
5. 存在 `material_missing` 降级 → `insufficient_evidence`。
6. 其余 → `ok`。

任何中途异常都保留已落盘的部分结果，`status` 与 `limitations` 同时更新，不假装通过。
