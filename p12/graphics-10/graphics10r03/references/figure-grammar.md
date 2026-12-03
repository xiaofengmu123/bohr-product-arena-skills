# 图形语法、导出规范与文件检查规则

本文件是 SKILL.md 的补充规范，脚本 `scripts/main.py` 按其实现。所有字段名即
figure_spec.json / evidence_map.json / result.json 的契约。

## 1. figure_spec.json 图形语法

设计单位 = 像素（`meta.width × meta.height`，默认 1600×1000），`meta.dpi`（默认
300）只决定物理尺寸换算，不改像素：物理宽度(英寸) = width / dpi。文本 `y` 一律
按 SVG 基线语义解释；`font_size` 单位为设计像素。

```json
{
  "meta": {"title": "fig", "width": 1600, "height": 1000, "dpi": 300,
           "color_space": "RGB", "background": "#ffffff", "png_scale": 1.0},
  "layers": [{"id": "main", "label": "主图", "visible": true, "z": 0}],
  "elements": [
    {"id": "n1", "kind": "rect", "layer": "main", "x": 100, "y": 100,
     "w": 200, "h": 80, "rx": 6, "fill": "#cfe2f3", "stroke": "#333333",
     "stroke_width": 1.5, "evidence_id": "ev_001", "source_ref": "paper.pdf"},
    {"id": "t1", "kind": "text", "layer": "main", "x": 200, "y": 150,
     "text": "Label", "font_size": 22, "anchor": "middle", "fill": "#111111",
     "bold": false, "italic": false, "evidence_id": "ev_002"},
    {"id": "a1", "kind": "arrow", "layer": "main", "x1": 300, "y1": 120,
     "x2": 500, "y2": 120, "stroke": "#c00000", "stroke_width": 2,
     "arrow_size": 12, "evidence_id": "ev_003"}
  ],
  "legend": [{"label": "处理组", "color": "#cfe2f3", "marker": "rect",
              "evidence_id": "ev_004"}],
  "annotations": [{"text": "A", "x": 24, "y": 40, "font_size": 18}]
}
```

`kind` 取值：`rect`、`circle`、`ellipse`、`line`、`arrow`、`polyline`、
`polygon`、`text`。每个图元可携带 `evidence_id` / `source_ref`，渲染器把它们写成
SVG 的 `data-evidence-id` / `data-source-ref` 属性，图元与证据可机器复核。

- `rect`：`x,y,w,h,rx`；`circle`：`cx,cy,r`；`ellipse`：`cx,cy,rx,ry`。
- `line`/`arrow`：`x1,y1,x2,y2`（`arrow` 在终点绘制实心三角箭头）。
- `polyline`/`polygon`：`points = [[x,y], ...]`。
- `text`：`x,y,text,font_size,anchor(start|middle|end),fill,bold,italic`。

## 2. evidence_map.json 证据映射

每条证据必须含 `locator`（结构化定位）与 `quote`（逐字原文），二者缺一不可，
否则 `check` 判定为问题。`status` 五态：

- `confirmed`：quote 支持 claim；
- `inferred`：合理推断，`notes` 写推理链；
- `pending_human`：需人工核验；
- `conflict`：两来源不一致，两条都记录；
- `not_reported`：材料未记载，用于显式负向核验（如“无浓度/无时间点”）。

```json
[
  {"id": "ev_001", "claim_kind": "entity", "claim": "A 激活 B",
   "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"},
   "quote": "A activates B", "status": "confirmed", "basis": "text",
   "maps_to": ["a1"], "notes": ""}
]
```

## 3. 导出规范（规范导出）

| 项 | 要求 | 检查方式 |
|-|-|-|
| SVG | XML 可解析，含 width/height/viewBox，分层 `<g>`，`<text>` 可编辑 | `xml.etree` |
| PNG | `\x89PNG` 魔数 + IHDR 宽高，pHYs 标 300dpi（11811 ppm） | `struct` 读 IHDR |
| PDF | `%PDF-` 开头、`%%EOF` 结尾、至少 1 页 | 字节检查 |
| 尺寸一致 | PNG 宽高 ≈ SVG 声明尺寸 × png_scale（±2px） | `check` 比对 |
| 色彩空间 | 按 meta.color_space 声明（RGB/CMYK），导出记录回写 | export_files |
| 字体 | 外部渲染器 `rasterized`；内置 PDF `standard-font`（Helvetica 非嵌入） | export_files.font_check |

内置确定性渲染：SVG 全程纯标准库；PNG 用 5×7 位图字模（非 ASCII 字符以占位/近似
字形呈现，如实标注）；PDF 为标准 Helvetica（Latin-1 以外字符以 `?` 替代并记录）。
外部工具（rsvg-convert / cairosvg / inkscape / magick）可用时优先，以获得更高保真
度，此时 `deterministic=false` 并如实标注 `tool-dependent`。

## 4. 文件检查报告（file_checks）

`check` 生成：`svg`、`png`、`pdf`、`dimension_consistency`、`contract`、
`determinism` 六项；每项 `ok` 为布尔。`determinism` 通过重渲染 SVG 并比较字节哈希
验证“同输入同产物”。任何一项 `ok=false` 都写回 result.json 并在
`uncertainty`/`degradations` 说明原因。
