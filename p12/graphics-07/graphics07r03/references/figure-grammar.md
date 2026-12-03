# 荧光显微组图语法与比例尺规范

本文定义本 Skill 的图面语法、比例尺推导规则与确定性约定。渲染器
`scripts/core_impl.py` 与本文逐条对应，改动规范需同步改动渲染器并重跑自检。

## 1. 组图元素

| 元素 | 必填 | 语义 |
|---|---|---|
| panel | 是 | 一张源图像占一个 panel；顺序由文件名排序决定 |
| grid | 是 | 行列由 `case.json.grid` 指定；缺省 `cols=ceil(sqrt(n))`、`rows=ceil(n/cols)` |
| label | 是 | 面板字母 A、B、C…；可用 `case.json.panel_labels` 覆盖 |
| channel | 否 | 通道名，决定描边色与图例；未知通道用灰 `#999999` 并记 uncertainty |
| scale bar | 条件 | 仅在能确定像素尺寸时绘制；见 §2 |
| legend | 条件 | 有 channel 时按面板顺序绘制 |
| title | 否 | 取 `case.json.title` 或 `figure_title` |

## 2. 比例尺（本任务的科学核心）

**原则：没有像素尺寸（µm/px）就不画比例尺，绝不编造物理尺度。** 比例尺是
"物理长度→像素长度"的可逆换算，缺失校准数据时画出的线在科学上是错误的。

### 2.1 像素尺寸来源与优先级

1. `case.json` 显式字段：`pixel_size_um` / `pixel_size_nm` / `pixel_size` /
   `um_per_px` / `scale_um_per_px`（优先 `_um`）。
2. 图像内嵌元数据（由 `extract` 解析）：
   - OME-TIFF `ImageDescription` 的 `PhysicalSizeX` / `PhysicalSizeXUnit`；
   - ImageJ 风格 `pixelWidth=` / `unit=`（TIFF ImageDescription 或 PNG tEXt）；
   - PNG `pHYs`（unit=1 时 pixels/meter → µm/px）；
   - TIFF `XResolution` + `ResolutionUnit=2(inch)` → `25400/DPI` µm/px。
3. 单位统一为 µm：nm→×1e-3，m→×1e6，mm→×1e3，cm→×1e4；未知单位按 µm 处理
   并写 uncertainty。

每条像素尺寸都必须进入 `evidence_map`，`locator` 写明文件与标签，
`quote` 记录逐字元数据片段（如 `PhysicalSizeX="0.1325"`）。

### 2.2 长度选择（确定性，无随机）

- 目标比例尺长 ≈ 图宽 × 20%（可用 `case.json.scalebar_fraction` 覆盖）。
- 取整到 "好看值"：`1 / 2 / 5 × 10^n`（保留三位小数）。
- 像素长度 = 物理长度 / 像素尺寸，四舍五入到 0.01 px。
- 单位：长度 ≥ 1 µm 用 µm，< 1 µm 换算为 nm。

### 2.3 绘制样式

- 位置：panel 右下角，距边 16 px；标注在线上方 6 px。
- 样式：黑色 7 px 描边衬底 + 白色 4 px 内线（明场/暗场均可见），
  标注白字黑描边（`paint-order="stroke"`）。
- 每个比例尺图元带 `data-evidence-id` 指向其像素尺寸证据。

## 3. 通道配色（确定性查表）

DAPI/Hoechst 蓝 `#0055FF`、GFP/EGFP/FITC/Alexa488 绿 `#00AA00`、
mCherry/RFP/Alexa594 红 `#FF0000`、Cy5/Alexa647 品红 `#AA00AA`、
明场/相差/DIC 灰 `#808080`、merge/overlay 白 `#FFFFFF`。
`case.json.channel_colors` 为 `{通道名: 颜色}` 映射，优先级高于查表；
通道归一化后仍未知则用 `#999999` 并在 uncertainty 声明。

## 4. 布局与确定性约定

- 材料发现后按文件名字典序排序，panel 顺序、行列、坐标全部由该顺序唯一决定。
- `canvas`：`width = 2*margin + cols*cell_w + (cols-1)*gap`，高度同构；有标题加 60。
- 所有坐标、比例尺像素长度在写入 spec 前定点舍入（坐标整数，长度 0.01 px）。
- 不使用随机数、不依赖 dict 遍历顺序（JSON 输出 `sort_keys=True`）、
  SVG 元素按固定顺序写出。
- 确定性内容 = `figure_spec.json` + `figure.svg` + result.json 中除
  `runtime.started_at` 与 `change_log[].time` 外的全部字段；`content_sha256`
  对 `figure.svg` 字节计算，供两次运行比对。

## 5. 可编辑源文件

- `figure.svg` 分层：`layer-background`、`layer-panels`、`layer-legend`。
- 每个 panel 是独立 `<g>`，内含 `<image href>`、面板字母、比例尺组；
  改标签只改对应 `<text>`，不整张重画。
- `data-source-ref` 指向源文件，`data-evidence-id` 指向证据，机器可复核。
