# 中间表示规范：plan.json 与 figure_model.json

本包的强化方向是**中间表示与可复核**。任何材料都不直接「画出来」，而是先解析成两份
结构化中间产物；渲染只是中间表示的纯函数。这样做的收益是：

- **可复核**：每个图元、数值、比例尺都能指回 `locator` + 逐字 `quote`。
- **可重绘**：改数据（像素尺寸、通道、面板）只改 `figure_model.json`，重跑
  `render` 即得到一致的新图，无需整张重画。
- **确定性**：布局无随机，同一模型重复渲染逐位一致。

## 1. plan.json（执行计划层）

描述「读到了什么、将产出什么、按什么预算执行」，字段：

| 字段 | 含义 |
|---|---|
| `schema_version` | 中间表示版本 |
| `case_id` | 案例标识 |
| `goal` | 任务目标（荧光显微组图与比例尺） |
| `inputs` | 发现的材料清单与路径、警告 |
| `decisions` | 关键决策：figure_kind、渲染后端、比例尺策略、确定性约定 |
| `budget` | `total_seconds=900`、`max_model_requests=64`、`first_partial_by_seconds=180` |
| `phases` | 四阶段：骨架 → 抽取建模 → 成图导出 → 复核收尾，各含输入输出与时间/请求预算 |
| `artifacts` | 全部交付物与中间产物路径清单 |

## 2. figure_model.json（图形模型层，render-ready）

这是渲染的唯一事实来源。所有坐标都是**已解析的像素坐标**，渲染器不得再自行计算布局。

| 字段 | 含义 |
|---|---|
| `canvas` | `width_px/height_px/background`，默认 1600×1100 |
| `title` | 图题文字与坐标 |
| `panels[]` | 面板数组，见下 |
| `legend` | 图例项（通道名 + 配色），与 `panels[].channels` 同源 |
| `scale` | `pixel_size_um`、`derived`、`derivation`、`evidence_id` |
| `evidence_map[]` | 全部证据条目（id/claim/source_ref/locator/quote/status/basis/maps_to） |
| `uncertainty[]` | 逐条：item/reason/impact/mitigation |
| `stats` | `n_panels`、`n_scalebars_computed`、`pixel_size_known` 等自检计数 |

### 2.1 面板（panel）字段

- `id` / `label`：如 `panel_A` / `A`。
- `x/y/w/h`：面板网格单元（面板框）。
- `label_x/label_y`：面板字母标签位置。
- `image`：`ref`（原文件名）、`abs_path`、`format`、`src_w/src_h`（由头部探测得到，
  不解码像素）、`display`（contain-fit 后图像实际绘制区域：`scale/x/y/w/h`）。
- `channels`：该面板通道名。
- `evidence_ids`：本面板引用的证据 id。
- `scale_bar`：比例尺对象，见下。

### 2.2 比例尺对象（科学正确性的核心）

比例尺必须与**显示后**的图像匹配，不能假设 1:1 显示。本包的计算公式显式写入模型：

```text
display_scale = min(panel_w / src_w, panel_h / src_h)   # contain-fit 缩放因子
length_px     = round(length_um / pixel_size_um * display_scale)
```

其中 `length_um` 从候选集 `[0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000]`
中选取，使 `length_px` 约占显示图像短边的 8%–35%（偏好 15%）。

比例尺对象字段：`length_um`、`length_px`、`thickness_px`、`display_scale`、`x/y`
（显示图像右下角内）、`color`、`computed`、`evidence_id`、`formula`。

**硬规则**：`pixel_size_um` 未知时 `computed=false`，绝不臆造长度；此时不画比例尺，
并在 `uncertainty` 与 `pending_human` 中显式声明 `not_reported`。

### 2.3 像素尺寸来源优先级

1. `case.json` 中显式的 µm/pixel（键含 `pixel|px` 且含 `um|micron`）。
2. OME-TIFF 的 `ImageDescription` XML 中 `PhysicalSizeX`（µm）。
3. 物镜倍率 + 相机像素尺寸（µm）的换算 `sensor_px_um / magnification`（标 `derived=true`）。

## 3. 渲染器约定

- SVG：分层 `<g>`，图元带 `data-kind`、`data-evidence-id`、`data-source-ref`、
  `data-length-um`，可机器复核；源图像用 `<image>` 引用（PNG/JPEG/GIF/SVG）。
- PDF：纯标准库矢量输出（Helvetica 文本 + 矩形 + 比例尺；JPEG 源图以 DCTDecode 内嵌；
  非 ASCII 的 µ 转写为 `um` 并在 export_files.note 声明）。
- PNG：优先外部光栅器（rsvg-convert/inkscape/ImageMagick/Chromium）；无外部工具时用
  内置标准库光栅降级（面板/比例尺真实绘制，文字为 5×7 位图，非 ASCII 转写并声明）。

## 4. 复核方式

```bash
python -B scripts/main.py render --spec /app/work/figure_model.json --svg /app/output/figure.svg
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

改 `figure_model.json` 中任何 `pixel_size_um` / `channels` / `panels` 后重跑 `render`
即重绘；`validate` 会检查 evidence_map 的 `locator`/`quote` 完整性、SVG 可解析、
PDF 魔数、导出件存在性。
