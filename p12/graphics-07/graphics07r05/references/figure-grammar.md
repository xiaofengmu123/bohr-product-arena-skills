# 荧光显微组图与比例尺规范（figure-grammar）

本文件规定本 Skill 的图面语法与换算规则，供渲染器与人工复核共同遵守。

## 1. 比例尺换算（唯一合法来源：像素物理尺寸）

物理长度到图上像素长度：

```
scale_bar_pixels = length_physical / pixel_size
```

- `pixel_size` 单位从元数据读取（µm/px 或 nm/px），缺省假定 µm。
- `length_physical` 从 1/2/5×10ⁿ 序列（0.1 µm … 100000 µm）选「好看」值，
  且使 `scale_bar_pixels` 落在图像宽度的 4%–70% 之间；有目标长度时取最接近者。
- 渲染到画布时按显示缩放等比换算：
  `display_px = scale_bar_pixels * (panel_w / native_image_width)`。
- 缺 `pixel_size` 时**不画比例尺**，标「比例尺未报告」，status=`not_reported`。

## 2. 通道识别与配色

优先级：元数据 `channels/channel/dyes/stains/panels/images` 显式声明 → 文件名推断。
常见荧光染料配色表（无元数据时用于图例与通道标签）：

| 染料/通道 | 颜色 |
|---|---|
| DAPI / Hoechst | #1f6fd6（蓝） |
| GFP / EGFP / FITC / Alexa488 | #1fa03c（绿） |
| YFP | #a8c400 |
| TRITC / Rhodamine / Alexa555 / Cy3 / mCherry / RFP / tdTomato | #d92626（红） |
| Cy5 / Alexa647 / Alexa633 / far red | #9b26b6（品红/远红） |
| merge / composite / overlay | #7f7f7f |
| brightfield / DIC / phase | #9e9e9e |

元数据显式指定颜色时以元数据为准；文件名推断一律标 `inferred`。

## 3. 多面板布局

- 面板按网格排列：≤1 个单列，≤4 个 2 列，更多 3 列；行列自动计算。
- 每面板固定元素：图像、面板字母（左上，A/B/C…）、通道标签（右上）、
  比例尺（右下，缺像素尺寸时标「比例尺未报告」）。
- 面板字母白字黑描边（paint-order=stroke），保证任意底图上可读。
- 图例由 `legend` 列表驱动，与 `panels` 的通道/配色同源，避免手工不一致。

## 4. SVG 分层与可编辑性

- 根 `<svg>` 含 `<metadata id="provenance">`。
- `<g id="panels">` → 每面板 `<g data-kind="panel" data-evidence-id=... 
  data-source-ref=... data-channel=...>` → 图像层/标注层/比例尺层。
- 比例尺组 `data-kind="scale-bar"` 带 `data-length`、`data-unit`、
  `data-pixels`、`data-pixel-size`，可机器复核换算是否正确。
- 文本用系统无衬线字体，SVG 文本可编辑，改标签不整张重画。

## 5. 证据溯源

- `evidence_map` 每条 `{id, claim_kind, claim, source_ref, locator{file,anchor},
  quote, status, basis, maps_to, notes}`。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断）、
  `pending_human`、`conflict`、`not_reported`（显式负向核验）。
- 图元与证据通过 `data-evidence-id` ↔ `evidence_map[].maps_to` 互指。
