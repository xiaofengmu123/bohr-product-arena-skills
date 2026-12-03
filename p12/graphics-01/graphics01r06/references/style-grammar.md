# 风格令牌与图模型语法（style-grammar）

本文件规定三份中间表示的字段语义、合法性规则与机器化校验标准。所有字段均为
UTF-8 JSON；未知键保留、不删除、不改名。

## 1. figure_model.json（内容模型）

```json
{
  "schema": "figure-model/v1",
  "figures": [{
    "figure_id": "fig1",
    "source_ref": "/input/fig1.png",
    "title": "可选标题",
    "preserve": {"orientation": "horizontal", "layout": "left-to-right"},
    "objects": [
      {"id": "n1", "class": "protein", "label": "P1", "count": 2,
       "evidence_ids": ["ev_1"], "sub_labels": []}
    ],
    "relations": [
      {"from": "n1", "to": "n2", "type": "activates", "label": "激活"}
    ]
  }]
}
```

规则：

- `objects[].count` 必须与 `evidence_ids` 指向的证据 `count` 之和相等（`validate` 机器核验）。
- `relations` 的 `from`/`to` 必须引用本图 `objects[].id`；`type` 如实写方向关系
  （如 `activates`/`inhibits`/`binds`/`->`），不臆造。
- `preserve.orientation` 取值 `horizontal | vertical`，`layout` 写原文版式方向
  （如 `left-to-right`/`top-to-bottom`）；生成前后必须一致。
- **内容模型不含任何视觉样式**；颜色、字体、线宽一律不进本文件。

## 2. style_config.json（风格令牌）

```json
{
  "schema": "style-config/v1",
  "palette": {"background": "#FFFFFF", "text": "#0F172A", "primary": "#2563EB",
              "secondary": "#F59E0B", "accent": "#10B981", "neutral": "#94A3B8",
              "stroke": "#334155"},
  "font": {"family": "sans-serif", "title_size": 20, "label_size": 12, "legend_size": 10},
  "stroke": {"line_width": 1.6, "arrow_len": 14, "arrow_head": 7},
  "object_classes": {
    "protein": {"fill": "#2563EB", "stroke": "#1E40AF", "shape": "rect", "icon": ""},
    "complex": {"fill": "#F59E0B", "stroke": "#B45309", "shape": "circle", "icon": ""}
  }
}
```

规则：

- **每个 `object class` 只允许一套 `{fill,stroke,shape,icon}`**；若案例要求同一对象在不同
  图稿有差异，必须在 `change_log` 写明理由，否则视为单图私改。
- 系列图共享同一份 style_config；prompt 风格块必须逐字由本文件展开（`validate` 核验
  plan 各图 style_block 逐字相同）。
- `shape` 取值 `rect | circle | hexagon | path`；`icon` 留空表示无图标，非空写
  `asset_id` 或内联 SVG 路径说明。

## 3. plan.json（生成计划）

```json
{
  "schema": "generation-plan/v1",
  "style_block": "统一风格块（逐字）",
  "style_tokens": {"palette": ["primary"], "font": ["label_size"], "stroke": ["line_width"]},
  "figures": [{
    "figure_id": "fig1",
    "style_block": "统一风格块（逐字）",
    "content_block": "P1(×2) → C1(×1)",
    "asset_ids": ["a1"]
  }]
}
```

规则：

- 顶层 `style_block` 与每图 `style_block` 必须**逐字相同**；`validate` 校验变异数 ≤1。
- `content_block` 由 figure_model 展开，只随图变化；不得混入风格信息。
- `asset_ids` 引用的每个素材必须已在 asset_mapping 登记（`validate` 核验引用闭合）。

## 4. asset_mapping.json（素材对应关系）

```json
{
  "schema": "asset-mapping/v1",
  "assets": [{
    "asset_id": "a1", "source_ref": "/input/fig1.png",
    "locator": {"page": 1, "anchor": "node P1"}, "quote": "逐字原文",
    "description": "视觉说明（形状/配色/朝向）"
  }],
  "stage_mapping": [{"figure_id": "fig1", "asset_ids": ["a1"]}]
}
```

规则：每条 asset 必须含 `locator` 与逐字 `quote`；`stage_mapping` 覆盖所有要求图稿。

## 5. evidence_map.json（证据）

每条必须含 `locator` + `quote` + `basis` + `status`；`status` 五态见 SKILL.md §7。
`maps_to` 关联 figure_model 的对象 id，使「图元 ↔ 证据」双向可回溯。

## 6. 最小完整示例（两图系列，展示三份中间表示如何互相咬合）

输入材料给出两张图，均含对象 P1（×2）与 C1（×1），二者为「激活」关系，版式为
左右排布；可用素材 a1 为 P1 的图标。抽取后三份中间表示如下：

```json
// figure_model.json —— 只答「画什么」
{"schema":"figure-model/v1","figures":[
  {"figure_id":"fig1","source_ref":"/input/fig1.png","title":"图一",
   "preserve":{"orientation":"horizontal","layout":"left-to-right"},
   "objects":[
     {"id":"n1","class":"protein","label":"P1","count":2,"evidence_ids":["ev_1"]},
     {"id":"n2","class":"complex","label":"C1","count":1,"evidence_ids":["ev_2"]}],
   "relations":[{"from":"n1","to":"n2","type":"activates","label":"激活"}]},
  {"figure_id":"fig2","source_ref":"/input/fig2.png","title":"图二",
   "preserve":{"orientation":"horizontal","layout":"left-to-right"},
   "objects":[
     {"id":"n1","class":"protein","label":"P1","count":2,"evidence_ids":["ev_3"]},
     {"id":"n3","class":"cell","label":"CellX","count":1,"evidence_ids":["ev_4"]}],
   "relations":[]}
]}

// style_config.json —— 只答「怎么画」，两图共享
{"schema":"style-config/v1",
 "palette":{"background":"#FFFFFF","text":"#0F172A","primary":"#2563EB",
            "secondary":"#F59E0B","stroke":"#334155"},
 "font":{"family":"sans-serif","title_size":20,"label_size":12,"legend_size":10},
 "stroke":{"line_width":1.6,"arrow_len":14,"arrow_head":7},
 "object_classes":{
   "protein":{"fill":"#2563EB","stroke":"#1E40AF","shape":"rect","icon":"a1"},
   "complex":{"fill":"#F59E0B","stroke":"#B45309","shape":"circle","icon":""},
   "cell":{"fill":"#10B981","stroke":"#047857","shape":"circle","icon":""}}}

// plan.json —— 风格块逐字相同，内容块随图变，素材引用 asset_id
{"schema":"generation-plan/v1",
 "style_block":"无衬线字体；主色 #2563EB；线宽 1.6；节点圆角矩形/圆形",
 "figures":[
  {"figure_id":"fig1","style_block":"无衬线字体；主色 #2563EB；线宽 1.6；节点圆角矩形/圆形",
   "content_block":"P1(×2) →(激活) C1(×1)","asset_ids":["a1"]},
  {"figure_id":"fig2","style_block":"无衬线字体；主色 #2563EB；线宽 1.6；节点圆角矩形/圆形",
   "content_block":"P1(×2) 与 CellX(×1)","asset_ids":["a1"]}]}
```

`validate` 会机器核验：fig1/fig2 的 style_block 逐字相同；plan 引用的 a1 已登记；
fig1 中 n1 的 count=2 与 ev_1.count 一致。替换 fig2 时只需改 fig2 的内容块，复用
style_config 与 asset_mapping。
