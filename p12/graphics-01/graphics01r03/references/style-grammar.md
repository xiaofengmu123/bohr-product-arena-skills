# 风格令牌与图面语法（style-grammar）

本文件规定 `style_config.json`、`asset_mapping.json`、`figure_spec.json` 的字段语义，
以及确定性 SVG 渲染的图面约定。三个文件均为可编辑 JSON，是「复现性」的单事实来源。

## 1. style_config.json（风格令牌，定义一次）

```json
{
  "schema": "style-config/v1",
  "palette": {
    "background": "#ffffff", "text": "#1a1a1a",
    "node_fill": "#eef3fb", "node_stroke": "#2b5c8a", "edge_stroke": "#4a4a4a"
  },
  "font": {"family": "Arial, Helvetica, sans-serif", "size": 14,
           "label_size": 12, "title_size": 16},
  "line": {"node_width": 1.6, "edge_width": 1.8},
  "arrow": {"type": "closed|none", "size": 9},
  "object_classes": {
    "cell":     {"shape": "ellipse", "fill": "#eef3fb", "stroke": "#2b5c8a", "sw": 1.6},
    "protein":  {"shape": "roundrect", "fill": "#f7efe6", "stroke": "#8a5a2b", "sw": 1.4},
    "receptor": {"shape": "rect", "fill": "#eaf5e9", "stroke": "#2b8a3e", "sw": 1.4}
  }
}
```

- `object_classes` 的键是「对象类别名」，值是该类别**唯一**画法：`shape` 决定几何
  （`ellipse|circle|rect|roundrect|diamond|hexagon`），`fill/stroke/sw` 决定配色描边。
- 未登记类别回退到 `palette.node_fill/node_stroke` 与 `shape=ellipse`；回退应在
  `uncertainty` 记录，避免把「未定义」伪装成「已统一」。

## 2. asset_mapping.json（素材对应关系）

```json
{
  "schema": "asset-mapping/v1",
  "assets": [
    {"asset_id": "icon-enzyme", "source_ref": "/input/assets/enzyme.svg",
     "locator": {"file": "enzyme.svg", "anchor": "path#glyph"},
     "quote": "酶图标（六边形 + 中心字母 E）", "visual": "hexagon, stroke #2b8a3e"}
  ],
  "stage_mapping": [
    {"figure_id": "fig1", "uses": ["icon-enzyme"],
     "applies_to": "all"},
    {"figure_id": "fig2", "uses": ["icon-enzyme"],
     "applies_to": "node n3"}
  ]
}
```

- `assets`：登记案例给定素材；`locator` + `quote` 必填，`visual` 描述视觉特征。
- `stage_mapping`：图稿 → 素材的引用关系；`applies_to` 表示素材作用范围
  （`all` 或具体图元 id）。新增/替换图稿时只增改该图映射，不重写其它条目。

## 3. figure_spec.json（图稿规格，内容块）

```json
{
  "schema": "figure-spec/v1",
  "figures": [{
    "figure_id": "fig1",
    "source_ref": "/input/fig1.png",
    "title": "可选标题",
    "viewbox": {"w": 800, "h": 600},
    "layout_orientation": "horizontal|vertical|grid",
    "nodes": [
      {"id": "n1", "object_class": "cell", "x": 120, "y": 300, "w": 100, "h": 80,
       "label": "Cell A", "sub": "0.5 mM", "evidence_ids": ["ev_1"]}
    ],
    "edges": [
      {"id": "e1", "from": "n1", "to": "n2",
       "direction": "forward|backward|bidirectional|none",
       "label": "inhibits", "evidence_ids": ["ev_2"]}
    ],
    "preserve": {
      "objects": ["Cell A", "Cell B", "0.5 mM"],
      "object_count": 2, "edge_count": 1,
      "labels": ["Cell A", "inhibits"],
      "directions": {"e1": "forward"},
      "layout_orientation": "horizontal"
    }
  }]
}
```

- `nodes` 的 `label/sub`、`edges` 的 `label/direction`、`preserve` 全部从实际材料逐字抽取；
  `evidence_ids` 指向 `evidence_map`。
- `preserve` 是生成前后核对的内容不变量：对象名、数量、标签、方向、版式方向一项不差。
- 坐标 `x/y/w/h` 只决定排版，不改变科学内容；改坐标重跑 `render` 即可重绘。

## 4. 图面语法（确定性 SVG）

- 根节点含 `data-figure-id`；每个图元含 `data-object-id`，有溯源时另含
  `data-evidence-id`，便于把渲染结果逐图元指回证据。
- 节点按 `object_class` 取 `object_classes` 形状与配色；文本居中，`label` 为主标签、
  `sub` 为副标签；`<title>` 为整图标题。
- 边从源节点中心连到目标节点中心；`direction=forward` 在目标端加箭头，
  `backward` 在源端加箭头，`bidirectional` 两端加箭头，`none` 不加。
- 背景、线宽、字体、箭头均取自 `style_config`，故同输入必得同输出（字节一致）。

## 5. 确定性保证

- JSON 输出固定 `sort_keys` + 缩进 2 + 尾换行；列表保持 spec 给定顺序，不随机。
- 材料发现按文件名排序；SVG 无随机数、无时间戳（时间戳只允许出现在 result.json
  的 `runtime`/`change_log`）。
- `scripts/core.py` 的 `fingerprint()` 剔除 `runtime`/`change_log` 后做 SHA-256，
  供 `scripts/selftest.py` 验证「同输入两次产物一致」。
