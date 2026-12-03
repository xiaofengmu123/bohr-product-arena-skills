# 荧光显微组图语法与比例尺规范

本文件定义 `sci-fluorescence-panel` 生成的图面语法与比例尺计算规则，
供渲染、校验与人工复核统一遵循。每条图元必须能通过 `data-evidence-id` /
`data-source-ref` 指回 `evidence_map`。

## 1. 图面元素

| 元素 | 规范 | 溯源属性 |
|---|---|---|
| 面板 | 每个源图像一个面板，网格布局，边框线 | `data-source-ref` |
| 面板标签 | A、B、C… 大写字母，统一左上角 | `data-evidence-id`（若显式给出） |
| 通道标注 | DAPI/GFP/mCherry 等，面板标签下方，小号字 | `data-evidence-id` |
| 比例尺 | 白色填充、黑色描边横条 + 物理长度文字 | `data-evidence-id` |
| 标题 | 任务题面第一标题（若有） | 无 |

## 2. 比例尺计算（科学硬约束）

物理长度与像素的换算只有一条规则：

```
scale_bar_px = scale_bar_um / pixel_size_um_per_px
```

- `pixel_size_um_per_px` 只允许来自：材料逐字数值、TIFF OME-XML
  `PhysicalSizeX`、TIFF `ResolutionUnit`、PNG `pHYs`。
- `scale_bar_um` 若材料显式给出则原样采用；否则按图像宽度约 20% 在
  `[0.05,0.1,0.2,0.5,1,2,5,10,20,25,50,100,200,500,1000]` 中就近选取，
  并在 `scale_bars[].notes` 注明“自动选取”。
- 单位：`>=1 µm` 用 `µm`，`<1 µm` 用 `nm`（数值 ×1000）。
- 比例尺放在面板图像左下角内部，长度按显示缩放比例同步缩放，保证所见即所量。

**禁止行为**：无像素尺寸来源时绘制比例尺；编造 µm/nm 数值；用图像
“放大倍率”直接当像素尺寸；把 `ResolutionUnit` 缺省当 1 处理。

## 3. 通道配色惯例（仅标注用，不改图像像素）

| 标记 | 常规伪彩 |
|---|---|
| DAPI / Hoechst | 蓝 |
| GFP / Alexa 488 / FITC | 绿 |
| TRITC / mCherry / RFP | 红 |
| Cy5 / Alexa 647 | 远红 |

通道名只做文本标注，不做图像伪彩重映射；无法确定通道时留空并写
`not_reported`，不得臆测。

## 4. 布局与确定性

- 列数取“平方根向上取整”，上限 4 列；面板宽 560、高 460，边距 60，间距 40。
- 图像按 `preserveAspectRatio="xMidYMid meet"` 居中缩放，不变形。
- 字号、配色、间距全部固定；同一 `figure_spec.json` 两次渲染逐字节一致。

## 5. 证据溯源要求

- `evidence_map` 每条必须含 `locator`（file/line 或 file/field 或 JSON 路径）
  与 `quote`（逐字原文；二进制元数据为字段原文值）。
- `status`：`confirmed`（quote 支持 claim）、`computed`（由确认数值推导）、
  `not_reported`（材料未记载的负向核验）、`conflict`（两来源不一致）。
- 冲突不隐藏：同一指标两个来源不一致时，两条都记录并标 `conflict`。
