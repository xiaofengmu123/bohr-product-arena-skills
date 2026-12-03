# 视觉契约与图面语法（figure-style-unifier）

本文件规范 `visual_contract.json`、`asset_mapping.json`、`figure_spec.json`、
`evidence_map.json` 与渲染 SVG 的字段语法。所有字段只为「可复核、可复用、可重绘」服务；
材料或 case.json 中出现的未列字段仍应保留（只增不减）。

## 1. visual_contract.json（schema: visual-contract/v1）

单一风格事实源，全系列图共享同一份文件。字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | str | 固定 `visual-contract/v1` |
| `contract_id` | str | 契约标识，可选 |
| `palette` | obj | `background/node_fill/node_stroke/edge/text/accent` |
| `typography` | obj | `family/size_base/title_size/weight` |
| `stroke` | obj | `node_width/edge_width` |
| `arrow` | obj | `style`（`vee`）、`head_size` |
| `object_classes` | obj | 键=object class 名，值=该 class 的唯一画法 |

`object_classes` 每个值：

```json
{"shape": "circle|rect", "radius": 24, "fill": "#eaf1fb",
 "stroke": "#1f3a5f", "icon": "none", "width": 58, "height": 38}
```

规则：同一 object class 在整套图里只允许一套 `shape/fill/stroke/icon`；确需差异时在
result.json `change_log` 记录原因，不改主契约。

## 2. asset_mapping.json（schema: asset-mapping/v1）

```json
{
  "schema": "asset-mapping/v1",
  "assets": [
    {"asset_id": "a1", "source_ref": "/input/assets/icon_cell.svg",
     "locator": {"page": 1, "anchor": "icon_cell"}, "quote": "逐字/逐图说明",
     "visual_note": "圆形细胞，蓝色填充", "basis": "vision", "applies_to": ["fig1", "fig2"]}
  ],
  "stage_mapping": [
    {"figure_id": "fig1", "asset_ids": ["a1", "a2"], "role": "node|icon|texture"}
  ]
}
```

`assets[].locator` 与 `assets[].quote` 必填；`applies_to` 表示该素材要求覆盖的图稿。

## 3. figure_spec.json（图稿规格）

单文件可含一张图，或以 `{"figures": [...]}` 含多张；`render` 两种都接受。

```json
{
  "figure_id": "fig1",
  "title": "信号通路",
  "source_ref": "/input/fig1.png",
  "width": 640, "height": 400,
  "preserve": {"objects": ["细胞A", "细胞B"], "counts": {"细胞A": 2, "细胞B": 3},
               "directions": ["A→B"], "layout_orientation": "landscape"},
  "nodes": [{"id": "A", "label": "细胞A", "object_class": "cell", "x": 160, "y": 200,
             "count": 2, "evidence_id": "ev_1"}],
  "edges": [{"from": "A", "to": "B", "directed": true, "label": "激活", "evidence_id": "ev_2"}]
}
```

`preserve` 是内容不变量清单；`counts` 必须与材料逐项相等；节点缺 `x/y` 时按网格自动布局
（确定性）。

## 4. evidence_map.json

```json
{"id": "ev_1", "claim_kind": "object", "claim": "细胞A",
 "source_ref": "/input/fig1.png", "locator": {"page": 1, "anchor": "n1"},
 "quote": "逐字原文", "status": "confirmed", "basis": "vision", "maps_to": ["A"]}
```

`status`：`confirmed/inferred/pending_human/conflict/not_reported`；`basis`：
`vision/ocr/text`（OCR 需人工复核）。`quote` 是材料逐字片段，不得改写。

## 5. 渲染 SVG 图面语法

- 根节点 `<svg xmlns="http://www.w3.org/2000/svg" ...>`，含 `<title>` 与背景 `<rect>`。
- 节点图元写 `data-object-id`、`data-object-class`、`data-evidence-id`。
- 边图元写 `data-edge-from`、`data-edge-to`、`data-evidence-id`。
- 文字用 `typography.family`，字号取 `size_base`；计数用 `×N` 徽标。
- 生成 PNG 与 SVG 的节点、标签、方向、数量必须一一对应；PNG 由生图模型产出，
  SVG 由 `render` 依据同一 spec 确定性重绘，二者都受同一 visual_contract 约束。

## 6. 生图提示词组成（风格块逐字复用）

风格块由 visual_contract 展开，**所有图逐字相同**；内容块由每张 figure_spec 展开，
素材一律引用 `asset_id`，不在提示词里重复描述画法。

```text
[风格块：全系列逐字相同]
调色板：背景 {palette.background}，节点填充 {palette.node_fill}，描边 {palette.node_stroke}，
边 {palette.edge}，文字 {palette.text}。
字体：{typography.family}，正文 {typography.size_base}pt；线宽：节点 {stroke.node_width}，
边 {stroke.edge_width}；箭头：{arrow.style}。
对象画法（全系列唯一）：
- cell：{shape}，填充 {fill}，描边 {stroke}，图标 {icon}
（其余 object class 逐行列出，各只有一套画法）

[内容块：随图变]
图 {figure_id}《{title}》：版式方向 {preserve.layout_orientation}。
对象与数量（只画下列对象，不得增删改名）：细胞A ×2（asset_id=a1）、细胞B ×3（asset_id=a2）。
关系与方向：A → B（激活）。
保留不变量：对象/数量/方向/标签与原文一致，版式方向保持 {preserve.layout_orientation}。
```

关键：风格块一旦出现差异，就破坏「系列图统一」维度；某图确需例外时写 `change_log`，
不改共享风格块。
