# 图面语法与配置 schema（style-grammar）

本文件规定本 Skill 三份可复用配置的字段语义与 SVG 图元语法。所有 JSON 均为
UTF-8、无 BOM、缩进 2 空格；脚本以 `schema` 字段识别版本，未知字段保留不丢弃。

## 1. style_config.json（风格令牌，单一事实来源）

```json
{
  "schema": "style-config/v1",
  "name": "series-style",
  "canvas": {"background": "#ffffff", "margin": 40},
  "palette": {"primary": "#1A73E8", "accent": "#E8710A", "text": "#202124",
              "muted": "#5f6368", "neutral_fill": "#f1f3f4",
              "neutral_stroke": "#9aa0a6",
              "series": ["#1A73E8", "#E8710A", "#188038"]},
  "font": {"family": "Arial, Helvetica, sans-serif", "size": 14,
           "size_small": 12, "size_title": 18, "weight": "normal"},
  "line": {"width": 2.0, "color": "#5f6368", "dash": null},
  "arrow": {"head_size": 8, "width": 2.0, "color": "#5f6368"},
  "object_classes": {
    "node": {"shape": "rounded_rect", "fill": "#E8F0FE", "stroke": "#1A73E8",
             "stroke_width": 2.0, "radius": 10, "font_size": 14},
    "default": {"shape": "rect", "fill": "#f1f3f4", "stroke": "#9aa0a6",
                "stroke_width": 1.5, "radius": 6, "font_size": 14}
  }
}
```

规则：
- 每个 `object class` 在整套系列里只有一套 shape/fill/stroke/图标/字号；新对象类先
  在此注册，禁止在图稿级私改。确需单图差异时，写入 result.json 的 change_log。
- `object_classes.default` 兜底未注册类；`font.family` 缺字体时由系统无衬线替代并
  在 result.json 的 uncertainty 记录替换。

## 2. asset_mapping.json（素材对应关系）

```json
{
  "schema": "asset-mapping/v1",
  "assets": [
    {"asset_id": "a1", "source_ref": "/input/icon_enzyme.png",
     "locator": {"page": 1, "region": "icon 1"},
     "quote": "逐字文字或视觉描述", "basis": "vision",
     "visual_note": "蓝色圆形图标", "applies_to": ["enzyme"]}
  ],
  "stage_mapping": [
    {"figure_id": "fig1", "object_id": "n1", "asset_id": "a1"}
  ]
}
```

- `assets[]`：登记案例给定素材；`quote` 为逐字文字或（图像时）如实视觉描述，
  不得凭文件名脑补；`basis` 标 vision/ocr。
- `stage_mapping[]`：图稿对象 → 素材 id，供替换回收与新图复用；替换图稿时只改
  stage_mapping，不动 assets 语义。

## 3. figure_spec.json（图稿规格，内容程序化展开）

```json
{
  "schema": "figure-spec/v1",
  "style_ref": "style_config.json",
  "figures": [
    {"figure_id": "fig1", "source_ref": "/input/fig1.png",
     "width": 800, "height": 600, "title": "Fig. 1",
     "layout": "lr",
     "objects": [
       {"id": "n1", "class": "node", "label": "Enzyme",
        "x": 200, "y": 300, "w": 0, "h": 0, "evidence_ids": ["ev_1"]}
     ],
     "relations": [
       {"id": "r1", "from": "n1", "to": "n2", "kind": "arrow",
        "label": "activates", "evidence_ids": ["ev_2"]}
     ],
     "counts": {"node": 2, "arrow": 1},
     "preserve": ["direction", "node_count", "labels"]}
  ]
}
```

- `objects[].class` 必须命中 style_config 的 object_classes；`evidence_ids` 指回
  evidence_map，渲染时写入 `data-evidence-id`。
- `relations[].kind`：`arrow`（单向）、`directed`（同 arrow）、`bidirectional`；
  `from`/`to` 可写对象 id 或 `[x,y]`/`{"x":..,"y":..}` 坐标。
- `counts` 记录各类对象数量（与来源逐项相等）；`preserve` 为内容不变量清单，
  生成前后逐条核对。

## 4. SVG 图元语法（render 产物）

- 根 `<svg>` 含 width/height/viewBox；背景、`<defs>` 箭头 marker、`<g id="relations">`、
  `<g id="objects">` 分层，便于编辑。
- 每个对象/关系图元带 `data-object-id` 或 `data-relation-id`，并带
  `data-evidence-id`（逗号分隔多个 evidence id），实现图元 → 证据反向溯源。
- 文本用 `xml.sax.saxutils.escape` 转义；坐标取整保留 2 位小数；渲染确定性
  （无随机数），同一 spec 重复 render 输出一致。

## 5. 生图提示词拼接规则

提示词 = 风格块（由 style_config 逐字展开，所有图完全相同）+ 内容块（由
figure_spec 逐图展开，只描述对象/关系/标签/数量/方向）。素材引用 `asset_id`，
不重复粘贴视觉参数；PNG 由生图模型产出，SVG 由 render 程序化产出，两者共用同一
style_config，保证「同一风格」可被机器校验（SVG）与人工复核（PNG）。
