# 系列图风格系统：令牌、素材登记与提示词组合

本文件定义「可复用的风格系统」。核心原则：**风格只定义一次，图稿各自引用**。
新增或替换某张图时，只需改该图的 `figure_spec` 内容块，风格块与素材映射保持不变。

## 1. 风格令牌（style_config.json）

风格令牌是系列图视觉规则的单一事实来源。字段语义：

| 字段 | 含义 | 必填 |
|---|---|---|
| `schema` | 固定 `style-config/v1` | 是 |
| `palette` | 背景/节点/描边/文字/边/标题色 + 分类色板 `categorical` | 是 |
| `typography` | `family` 与 `sizes.title/label/caption` | 是 |
| `stroke` | 线宽、节点描边、箭头样式 | 否 |
| `object_render_rules` | 以 `object class` 为键，规定该类对象的填充、描边、图标画法 | 是 |
| `consistency_constraints` | 人读的一致性规则（同类同画法、同类同色、同级同字号） | 是 |

规则：同一 `object class` 必须只对应一套画法/图标/配色；分类色板中的颜色按类名
稳定映射，不随图稿顺序变化。**不得为不同图稿单独改令牌**——需要差异时用
`figure_spec` 的图级覆盖并写进 `change_log`，说明原因。

## 2. 素材对应关系（asset_mapping.json）

```json
{
  "schema": "asset-mapping/v1",
  "assets": [
    {"asset_id": "A1", "source_ref": "/input/assets/icon_x.png",
     "locator": {"page": 1, "anchor": "素材清单第 1 项"},
     "quote": "素材名称或逐字说明",
     "usage": "对象 class=receptor 的图标",
     "visual_note": "外轮廓圆角矩形，主色 #4C78A8",
     "applies_to": ["fig1", "fig2"]}
  ],
  "stage_mapping": [
    {"figure_id": "fig1", "assets_used": ["A1"], "role": "主图"}
  ]
}
```

- `assets`：登记案例给定的每个可用素材，`asset_id` 全局唯一且稳定。
- `stage_mapping`：图稿 → 使用素材的双向对应，替换图稿时据此回收/复用素材。
- 每个素材都要能指回来源（`locator` + `quote`），来源是图片时标注
  `basis=vision`（视觉识读）或 `basis=ocr`（OCR 识别，需人工复核）。

## 3. 图稿规格（figure_spec.json）

```json
{
  "schema": "figure-spec/v1",
  "figures": [
    {
      "figure_id": "fig1", "title": "...", "caption": "...",
      "source_ref": "/input/fig1.png", "orientation": "landscape",
      "preserve": ["object_ids", "labels", "relationship_kinds", "counts"],
      "objects": [{"id": "n1", "class": "receptor", "label": "...",
                   "evidence_id": "ev_1"}],
      "relationships": [{"from": "n1", "to": "n2", "kind": "activates",
                         "evidence_id": "ev_2"}],
      "counts": {"nodes": 3, "edges": 2}
    }
  ]
}
```

- `preserve` 是「内容不变量」：生成前后必须逐项核对，对象数量、标签、关系方向、
  版式方向（横/竖）不得被生图模型增删或改写。
- `objects[].id`、`relationships[].from/to` 与 `evidence_id` 保持稳定，供
  `data-*` 溯源与机器复核。

## 4. 提示词组合（风格块 + 内容块，同源引用）

每张图调用生图模型时，提示词由两部分拼接，风格块全系列**逐字相同**：

```text
[风格块] 学术示意图风格：白底；线条 #444444、2px；箭头实心；
节点圆角矩形、描边 #2C5F8A；对象 class=receptor 使用图标 A1（圆角矩形主色 #4C78A8）；
标签字体无衬线、13px；标题 22px；横版 1600x1000。
[内容块] 图 fig1：节点 n1=..., n2=..., n3=...；关系 n1→n2=激活（实心箭头）、
n2→n3=抑制（T 形端）。不得新增/删除/改名任何节点与关系。
```

规则：风格块由 `style_config.json` 程序化展开（同源），内容块由 `figure_spec.json`
展开；素材引用一律使用 `asset_id`，并给出视觉说明，避免模型自行发挥。

## 5. 一致性校验（跨图对比）

- 同一 `object class` 在图与图之间图标/填充/描边一致。
- 同一关系 `kind` 的端点样式（箭头/T 形/虚线）全系列一致。
- 标题/标签/图注字号与字体一致；子图编号位置一致。
- 任何图稿的 `counts` 与源材料逐项相等，不匹配必须回填 `uncertainty`。
