# 荧光显微组图语法（figure grammar）

本文件是 `figure_spec.json` 的权威语法说明，脚本 `pipeline.py` 的 `check/render/compose`
严格按此实现。目标是让「通道模型 / 面板布局 / 比例尺 / 图例」全部由**单一事实来源**
（spec + manifest）驱动，改数据或改 spec 可确定性重绘。

## 1. 两层分离

| 层 | 文件 | 内容 | 何时重建 |
|-|-|-|-|
| 元数据层 | `image_manifest.json` | 每张源图的宽/高/位深/颜色类型/来源路径 | `inspect` 阶段读图像头生成 |
| 视图层 | `figure_spec.json` | 画什么：通道、面板、画布、比例尺 | 抽取阶段由 Agent 据材料撰写 |

`figure_spec.json` 只按 `id` 引用通道，不内嵌像素；`image_manifest.json` 只记录测量到的
图像头事实，不混入绘图样式。渲染 = `spec + manifest + panels_map → SVG` 的纯函数。

## 2. figure_spec.json 结构

```json
{
  "case_id": "case-xx",
  "canvas": {"cols": 3, "rows": 1, "panel_w_px": 800, "gap_px": 40,
             "margin_px": 80, "bg": "#ffffff"},
  "pixel_size_um_per_px": 0.1625,
  "scale_bar": {"length_um": 20, "color": "#ffffff", "thickness_px": 8,
                "font_px": 34, "position": "bottom-right", "apply_to": "all"},
  "channels": [
    {"id": "ch_dapi", "name": "DAPI", "color": "#3f6bd8",
     "source": "/input/ch0.png", "display": {"min": null, "max": null}}
  ],
  "panels": [
    {"id": "p1", "label": "A", "kind": "channel", "channel": "ch_dapi"},
    {"id": "p2", "label": "B", "kind": "channel", "channel": "ch_gfp"},
    {"id": "p3", "label": "C", "kind": "merge", "channels": ["ch_dapi", "ch_gfp"]},
    {"id": "p4", "label": "D", "kind": "image", "source": "/input/brightfield.png"}
  ]
}
```

### 通道 channel

- `id`：包内唯一引用名。
- `name`：图例与面板标签所用名称（如 DAPI、GFP、α-tubulin）。
- `color`：伪彩色，`#RRGGBB`；图例色块、单通道面板色调、合并图加权色全部**同源**取自它。
- `source`：灰度源图（PNG/TIFF，模式 L/LA；若为 RGB 则由 Agent 先转灰度）。
- `display.min/max`：显示范围；为空则取该通道实际 min→max 线性拉伸。

### 面板 panel

- `kind`：`channel`（单通道，用 channel.color 伪彩色显示）、
  `merge`（把 `channels` 列表加权叠加）、`image`（已着色的现成图，按原样显示）。
- `label`：面板字母 A/B/C…，唯一。
- `channel` / `channels` / `source`：三种 kind 分别取用，互斥。

## 3. 比例尺的物理单位规则（核心正确性）

比例尺不是装饰，是**物理测量**：

```
bar_px = length_um / pixel_size_um_per_px * scale_factor
scale_factor = panel_w_px / crop_w          # crop_w = 源图短边（中心裁剪后边长）
```

- `pixel_size_um_per_px` 必须来自材料（case.json、OME-XML/TIFF 的 `PhysicalSizeX`、
  或题面文字），**缺失时不得猜测**：scale bar 记 `pending_human`，面板只画图像与标签。
- 每个面板的 `scale_factor` 在 `check` 阶段计算并写 `scale_map.json`，渲染与校验都用它；
  避免「缩放图像后按原像素尺寸画比例尺」的量级错误。
- `length_um` 若题面未指定，取 `1/2/5 × 10^n` 的「整齐值」，使目标条长约为
  面板宽度的 20%；目标值通过 `nice_scale_length()` 计算。
- 同一 `scale_bar.apply_to=all` 时，所有同倍率面板必须使用**同一个物理长度**的条；
  `check` 会对像素尺寸不一致的面板发出 warning（可能为不同物镜，应拆分比例尺）。

## 4. 通道合并

单通道灰度图 `I_c ∈ [0,255]`，显示范围归一后：

```
n_c = clamp((I_c - min_c) / (max_c - min_c) * 255, 0, 255)
merged_RGB = min(255, Σ_c n_c · color_c)      # color_c 为 0..255 分量
```

- `merge` 面板的颜色只由各 `channel.color` 决定；`check` 校验图例与 merge 面板的通道集合
  完全一致（同源，不二次维护）。
- 默认线性 min→max；若题面给定显示范围，以题面为准并记录 locator。

## 5. 画布与导出

- 面板按 `cols × rows` 网格排布，每个面板为正方形 `panel_w_px`，间隙 `gap_px`，
  外边距 `margin_px`；整体 SVG 宽高由网格自动算出。
- 面板内：图像（`<image>`，相对路径引用 `panels/*.png`）+ 面板字母（左上）+ 比例尺
  （右下，白条黑字或按 `scale_bar.color`）+ 可选通道名。
- 合并图附图例：色块 + 通道名，颜色与 merge 面板的 channel.color 同源。
- 每个面板 `data-panel-id`、每个比例尺 `data-scale-um`、每个图元可带
  `data-evidence-id`/`data-source-ref`，供 `validate` 机器复核。

## 6. 状态与诚实标注

- 像素尺寸缺失、通道颜色未知、图像无法解码 → 写入 `uncertainty`/`pending_human`，
  不画或标注「推测」，**绝不编造 µm、通道名或颜色**。
- TIFF 像素解码不在标准库范围内：`inspect` 只读 TIFF 头（宽/高/OME-XML 元数据），
  `compose` 无法解码时记录 `degradation` 并让 Agent 用 Pillow/ImageMagick 先转 8-bit PNG。
