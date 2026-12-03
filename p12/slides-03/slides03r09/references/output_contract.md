# result.json 输出契约字段说明

`/app/output/result.json` 是每个案例的最终结构化结果，由两部分组成：

1. **题目 output_contract 的全部字段**：若 `/input/case.json` 含 `output_contract`，原样回填其键（缺值给 `null`/`[]`，不改名、不删未知键）；否则使用下方规范三字段。
2. **本 Skill 元数据字段**：`case_id / status / sources / uncertainty / pending_human / errors / degradations / change_log / runtime`。

## 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 优先 `case.json.case_id`→`id`→`armiId`，回退 `task.md` 的 `challenge_id`，最低 `unknown_case` |
| `status` | string | `ok` / `partial` / `insufficient_evidence` / `input_error` / `failed`（`init` 阶段为 `in_progress`） |
| `presentation` | object | 可编辑演示文件契约（见下） |
| `evidence_map` | object | 页级证据映射契约（见下，本 Skill 核心） |
| `render_record` | object | 渲染与版本记录契约（见下） |
| `sources` | array | 输入清点 `{rel, path, kind, size_bytes}` |
| `uncertainty` | array | 逐条降级记录 `{code, page?, detail}` |
| `pending_human` | array | 需人工裁定项 `{claim_id?, claim?, reason}` |
| `errors` / `degradations` | array | 运行期错误 / 降级处置 `{code, phase?, detail}` |
| `change_log` | array | `{at, phase, detail, status?}`，幂等去重 |
| `runtime` | object | `started_at / finished_at / phase_order` |

## 1. presentation

```json
{
  "pptx_path": "/app/output/deck.pptx",
  "pdf_path": "/app/output/deck.pdf",
  "png_paths": ["/app/output/s1.png"],
  "slide_count": 12,
  "page_plan": [{"index": 1, "title": "封面", "claim": "…",
                 "layout": "Title Slide", "notes": "讲稿",
                 "refs": ["materials/paper.txt#L3-5"]}]
}
```

- `page_plan` 每页至少含 `{index, title, claim, layout, notes, refs}`。
- 可编辑 slide 产物**必须**同时给真实渲染的 PDF/PNG 预览；`pdf_path` 以 `%PDF-` 开头、`png_paths` 以 `\x89PNG` 开头，否则记 `uncertainty`。

## 2. evidence_map（schema v2）

```json
{
  "schema": "evidence-map/v2",
  "pages": [{
    "page_index": 2, "page_title": "Method", "claims": [{
      "claim_id": "p2-c1", "claim": "…", "type": "fact", "status": "verified",
      "evidence": [{
        "locator": {"source": "extracted/paper.txt", "page": 3,
                    "line_start": 45, "line_end": 45},
        "quote": "材料原文逐字片段",
        "verbatim": true, "confidence": "exact",
        "matcher": "flexible_whitespace", "score": 1.0
      }],
      "notes": null
    }]
  }],
  "pending_human": [],
  "summary": {"pages": 12, "claims_total": 40, "verified": 35,
              "partial": 3, "source_conflict": 1, "pending_human": 1}
}
```

字段语义：

- `claim.type`：`fact`（事实）/ `number`（数值）/ `figure`（图）/ `table`（表）/ `method`（方法）/ `quote`（引用）。
- `claim.status`：`verified`（至少一条 evidence `confidence=exact`）；`partial`（仅 `fuzzy` 匹配）；`source_conflict`（多来源逐字片段不一致，两者都保留）；`pending_human`（未定位到可核对片段）。
- `evidence.locator`：`{source, page?, line_start, line_end}`；`page` 由换页符 `\f` 推导，无换页符省略。
- `evidence.quote`：材料原文逐字片段（非转述）。`confidence`：`exact`（容忍换行/多余空白、忽略大小写）或 `fuzzy`（句级词元重叠 ≥0.5）。
- `evidence.matcher`：`flexible_whitespace` / `sentence_overlap`，记录匹配算法，便于复核。

**硬规则**：未定位到的结论写 `pending_human` 且 `quote` 留空，禁止脑补；冲突信息标 `source_conflict` 并保留两个来源。

## 3. render_record

```json
{
  "source_files": [{"rel": "paper.pdf", "path": "…", "kind": "pdf",
                    "size_bytes": 123456, "sha256": "…"}],
  "template_file": "/input/template.pptx",
  "layouts_used": [{"layout": "Title Slide", "slides": [1], "substitute_for": null}],
  "fonts": [{"font": "Calibri", "role": "body", "fallback": "Arial",
             "status": "embedded_missing"}],
  "exports": [{"path": "…", "format": "pdf", "ok": true}],
  "integrity": {"zip_ok": true, "slide_count": 12, "masters": [], "layouts": [],
                "notes_slides": [], "media": [], "slide_layout_map": {}},
  "media": ["ppt/media/image1.png"],
  "checks": [{"name": "overflow_heuristic", "auto": true, "result": "warn",
              "detail": "…", "hits": []}]
}
```

- `source_files` / `template_file` 记录源文件与模板；`integrity` 由 `--phase validate` 静态生成，证明母版/版式继承关系可查（`slide_layout_map`：第 N 页 → layout → master）。
- 模板缺所需 layout 时用最接近版式并在 `substitute_for` 显式声明，不得谎称「已继承」。
- 字体缺失记录回退到 `fonts`，不假装存在。
- `checks` 是确定性检查结果；**静态检查 ≠ 渲染真相**，PDF/PNG 与 pptx 是否一致仍需人工核。

## status 判定（finalize）

- `ok`：pptx 存在且可解析 + `evidence_map.pages` 非空 + PDF 存在且魔数通过；
- `partial`：pptx 或 evidence_map 至少其一存在；
- `insufficient_evidence`：无可读输入材料；
- 缺材料 / 无法判断 / 运行失败分别写 `uncertainty` / `pending_human` / `errors`，不混为一谈。
