# result.json 输出契约（academic-slides-robust）

每个案例必须在 `/app/output/result.json` 交付一份结构化结果。字段规则：

1. **case.json 的 `output_contract` 优先**：其全部键原样回填，未知键不删、不改名、缺值给 `null`/`[]`。
2. 无论题目契约如何，都补齐本 Skill 的规范字段，保证结果可复核、失败可解释。

## 顶层必填字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 从 case.json 的 `case_id`/`id`/`armiId`，或 task.md 的 `challenge_id` 提取；找不到为 `unknown_case` |
| `status` | string | `ok` / `partial` / `insufficient_evidence` / `input_error` / `failed`，必须诚实 |
| `sources` | array | 实际读到的输入来源：case.json、task.md、材料（带 `rel`/`path`/`kind`/`size_bytes`） |
| `uncertainty` | array | 未满足项/需人工核对的点，逐条 `{code, page?, detail}` |
| `pending_human` | array | 证据缺口（quote 未定位、主观判断待定），绝不编造 |
| `errors` | array | 处理中发生的错误（如缺输入、坏 JSON、写盘失败） |
| `degradations` | array | 主动降级记录（如缺版式、缺字体、导出失败） |
| `change_log` | array | `{at, phase, detail, status?}`，按阶段去重追加 |
| `runtime` | object | `started_at` / `finished_at` / `phase_order` 等运行事实 |

## 三个规范契约字段

### `presentation` — 可编辑演示文件
```json
{
  "pptx_path": "/app/output/deck.pptx",
  "pdf_path": "/app/output/deck.pdf",
  "png_paths": ["/app/output/s1.png", "..."],
  "slide_count": 8,
  "page_plan": [
    {"index": 1, "title": "…", "claim": "…", "layout": "标题幻灯片",
     "notes": "讲稿", "refs": ["paper.pdf#p2"], "text_box": {"cx_emu": 0, "cy_emu": 0, "font_pt": 18},
     "body_text": "…"}
  ]
}
```
- `page_plan` 每页对应 `evidence_map.pages[]` 一个条目（同 `page_index`）。
- `text_box`/`body_text` 用于溢出启发式（可选，有则 `validate` 阶段自动检查）。

### `evidence_map` — 页级证据映射（schema v2）
```json
{
  "schema": "evidence-map/v2",
  "pages": [
    {"page_index": 1, "page_title": "…",
     "claims": [
       {"claim_id": "p1c1", "claim": "…", "type": "result", "status": "verified",
        "evidence": [
          {"locator": {"source": "paper.txt", "page": null, "line_start": 3, "line_end": 3},
           "quote": "We report an accuracy of 92.1% …", "verbatim": true,
           "confidence": 1.0, "matcher": "exact", "score": 1.0}
        ]}
     ]}
  ]
}
```
- claim 级字段：`claim_id` / `claim` / `type`（research_question|method|result|limitation|figure|…）/ `status`。
- evidence 级字段：`locator`（source + 行号）、`quote`（材料逐字原文）、`verbatim`（是否逐字命中）、
  `confidence` / `matcher`（exact|substring|fuzzy|not_found）/ `score`。
- 未定位到：`status=pending_human`，`quote` 保留但 `verbatim=false`，`confidence=0`，绝不伪造定位。
- 冲突数值：两条 evidence 都保留并标 `source_conflict`。

### `render_record` — 渲染与版本记录
```json
{
  "source_files": ["paper.pdf", "fig2.png"],
  "template_file": "template.pptx",
  "layouts_used": ["ppt/slideLayouts/slideLayout1.xml", "…"],
  "layout_map": [{"slide": "slide1.xml", "layout": "…", "master": "…",
                  "ph_in_slide": ["title", "body"], "ph_in_layout": ["title", "body"]}],
  "fonts": [{"face": "Calibri", "role": "latin", "status": "available|fallback:<face>"}],
  "exports": [{"kind": "pdf|png", "path": "…", "ok": true}],
  "integrity": {"pptx": {"ok": true, "slide_count": 8, "masters": ["…"], "layouts": ["…"]}},
  "media": [],
  "checks": [{"check": "pptx_structure|pdf_magic|png_magic|overflow_heuristic",
              "ok": true, "detail": "…", "error": null}]
}
```

## 状态语义

- `ok`：全部契约字段齐、产物可用、无未解决的 errors/degradations。
- `partial`：有产物但存在已记录的限制（缺版式、缺字体、某 quote 未定位等）。
- `insufficient_evidence`：输入材料不足以成稿（如空输入目录），骨架照常落盘。
- `input_error` / `failed`：输入或环境致命问题，但 result.json 仍为合法 JSON。

## 确定性保证

- 同一输入重复运行结果一致：固定随机种子（本 Skill 无随机步骤）、阶段幂等合并、
  `change_log` 去重、`runtime.started_at` 只在首次 init 写入。
- 脚本退出码：`0`=成功；`1`=失败但已尽力落盘部分结果；自检失败同理。
