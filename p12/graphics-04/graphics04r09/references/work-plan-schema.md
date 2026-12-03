# 中间产物 Schema（work-plan-schema）

本文件定义 extract 之后、render 之前两份中间 JSON，Agent 按此填写即可驱动管线。
两份文件都由 `scripts/main.py extract` 生成草稿，Agent 只做增量修改。

## 1. work_plan.json（勘误与双语排版计划）

```json
{
  "case_id": "…",
  "source": "/input/figure.svg",
  "figures": [{"path": "figure.svg", "kind": "svg",
               "cjk_font_available": "ok|missing|unknown"}],
  "corrections": [
    {"id": "fix_001", "element": "text-3", "match": "浓度",
     "original": "浓度", "replacement": "浓度 Concentration",
     "kind": "bilingual", "reason": "补齐英文标签",
     "basis": "glossary", "confirmed": true}
  ],
  "glossary": {"浓度": "Concentration"},
  "uncertainty": [],
  "pending_human": []
}
```

- `element`：与 extraction_report 中 `text_items[].id` 一致（无 id 图元为 `text-N`）。
- `match`：用于 render 前校验的原文子串；`original` 是改动前逐字 quote，二者通常相同。
- `replacement`：改动后全文；为空且 `kind` 非 `delete` 时 render 会跳过以防误删。
- `kind` 取值见 `bilingual-rules.md` §1；`basis` 取值见其 §4。
- `glossary` 由 extract 从 case.json 显式词典 + 图中既有混排对合并而来，Agent 可增补。

## 2. extraction_report.json（文字清点报告）

```json
{
  "case": {"case_id": "…", "case_keys": ["…"]},
  "materials": [{"path": "/input/figure.svg", "rel": "figure.svg",
                 "bytes": 1234, "text_items": [
                   {"id": "text-3", "x": "20", "y": "80",
                    "font_family": "Arial", "font_size": "12",
                    "anchor": "middle", "fill": "#000", "text": "浓度"}
                 ]}],
  "figures": [{"path": "figure.svg", "source": "/input/figure.svg",
               "kind": "svg", "text_items": […],
               "cjk_font_available": "ok"}],
  "warnings": []
}
```

- `text_items[].text` 是抽取到的当前文字，Agent 据此逐条核对、决定是否修正或补双语。
- PDF 材料没有 `text_items`，而是 `pdf: {text, note}`；图片/无文本层材料在 `warnings`
  中标注 OCR 需求，Agent 应转为 pending_human，不得编造。

## 3. 填写与渲染约束

1. 只改 `corrections`、`glossary`、`uncertainty`、`pending_human`，不改 `source`。
2. 每条 correction 的 `original` 必须是 extract 清点出的逐字文本（或 case.json 明确
   给出的字符串），禁止凭印象写。
3. 改完保存后运行 `python scripts/main.py render --plan … --svg /app/output/figure.svg`；
   如 `skipped` 非空，说明 `match` 与当前文本不符，需回到清点报告核对。
4. render 只改文字与 `font-family`，不改 `x/y/text-anchor/transform`；几何改动需求
   写入 `uncertainty` 并标 pending_human。
