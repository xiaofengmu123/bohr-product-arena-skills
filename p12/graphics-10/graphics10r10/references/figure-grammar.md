# 图形语法与中间态规范（figure-grammar）

本文件定义 `manifest.json` 内 `figure_spec` 的图面语法，以及
`evidence_map` / `provenance` 的字段语义。所有脚本只认这里的字段名。

## 1. figure_spec（单一数据源）

```json
{
  "meta": {"title": "", "width": 1000, "height": 700,
           "background": "#ffffff", "font_family": "Arial, Helvetica, sans-serif",
           "font_size": 14},
  "nodes": [ ... ], "edges": [ ... ],
  "legends": [ ... ], "annotations": [ ... ]
}
```

- `meta.width/height`：SVG 画布（逻辑单位，导出时按 300 DPI 换算像素）。
- `nodes` 与 `edges` 是图的主体；`legends` 必须与节点分类/边类型同源，禁止手写
  不一致的图例。

## 2. nodes

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | 是 | 全局唯一，SVG `id` 与 provenance.element 同用此值 |
| `label` | 是 | 可编辑文本，来自材料逐字名称 |
| `kind` | 否 | `entity/process/output/state/group/unknown`，决定默认配色 |
| `x/y` | 否 | 缺省时由 `auto_layout` 确定性分层布局 |
| `w/h` | 否 | 节点尺寸，默认 120×44 |
| `shape` | 否 | `rect/roundrect/circle/pill`，默认 roundrect |
| `fill/stroke/stroke_width/text_color` | 否 | 覆盖默认配色 |
| `evidence_id` / `source_ref` | 否 | 写入 SVG `data-evidence-id` / `data-source-ref` |

## 3. edges

| 字段 | 必填 | 说明 |
|---|---|---|
| `id/from/to` | 是 | `from/to` 必须指向存在的节点 id |
| `kind` | 否 | `activation/inhibition/containment/flow/causal/timeline/mapping/parallel/default` |
| `label` | 否 | 边文字，如「激活/抑制」 |
| `color/dash/head/stroke_width` | 否 | 覆盖 `kind` 的默认样式（`head` 取 `arrow/bar/none`） |
| `evidence_id` / `source_ref` | 否 | 同节点，写入 SVG |

方向语义必须与材料一致：`activation` 是箭头、`inhibition` 是平头（bar），
不可互换；`containment` 表示包含关系，不是并列。

## 4. legends / annotations

- `legends`: `{"label","color"}` 数组；渲染器横排置于右上角。图例与实体/边分类
  必须同源（改分类重跑 render 自动重绘）。
- `annotations`: `{"x","y","text","anchor","font_size","color"}` 数组，用于单位、
  子图编号、箭头标注等。

## 5. evidence_map（证据逐条溯源）

每条必须含 `id`、`claim`、`source_ref`、`locator`、`quote`、`status`、
`maps_to`；缺 `locator` 或 `quote` 时 `verify` 报错。

- `locator`：结构化定位，如 `{"page":3,"anchor":"para 2"}`。
- `quote`：材料**逐字原文**，不允许改写。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（notes 写推理链）、
  `pending_human`、`conflict`（两来源不一致，都记录）、`not_reported`
  （材料未记载，用于显式负向核验「无浓度/无时间点」）。
- `basis`：`text | ocr | table | figure`；`ocr` 时 sources 必须标
  「OCR 识别，需人工复核」。
- `maps_to`：本证据支撑的节点/边/图例 id 列表，与 SVG 的 `data-evidence-id`
  互指，机器可复核。

## 6. provenance（图元↔证据互指）

```json
{"element":"n1","kind":"entity","evidence_id":"ev_001","source_ref":"paper.txt",
 "mapping":"node label=蛋白 A","version":"v1","confirmed":true}
```

- `element` 是 SVG 图元 id；`evidence_id` 指回 evidence_map。
- 每次人工改动 bump `version` 并在 `change_log` 记录，保持可追溯。

## 7. 布局确定性

- 固定随机种子、无坐标时用拓扑分层布局（入边层级水平分列、层内纵向均布），
  同一 spec 两次渲染逐字节一致。
- 需要精确定位时显式给出 `x/y`，渲染器不再自动布局。
