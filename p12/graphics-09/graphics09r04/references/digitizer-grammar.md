# 曲线数字化图面语法（digitizer-grammar）

本文件规定「曲线图片 → 标定 → 恢复数据 → 可编辑重绘」的领域语法，是
`digitize_spec.json` 与 `recovered_data.json` 的字段语义来源。目标是把视觉观察
结构化、可复核，杜绝凭图片脑补坐标范围、标度或单位。

## 1. 输入材料与像素坐标约定

- 材料图片为栅格位图（PNG/JPEG/TIFF）或可栅格化 PDF（pdftoppm）。
- 像素坐标以**图像左上角为原点**，`px` 向右增大，`py` 向下增大；这与常见
  图像处理约定一致，标定锚点必须遵守，否则 y 轴会倒置。
- `plot_area = [x0, y0, x1, y1)` 表示坐标框包围盒（左、上、右、下，右/下为开区间）。
- PNG 支持纯标准库解码（8-bit RGB/RGBA）；JPEG/TIFF 只解析宽高/DPI 头，
  像素追踪需要先把 JPEG/TIFF 转 PNG 或由 Agent 提供显式像素点。

## 2. 坐标轴与标定

每个轴在 `digitize_spec.json` 的 `axes.<x|y>` 中声明：

| 字段 | 含义 | 缺失时 |
|-|-|-|
| `scale` | `linear` / `log10` / `unknown` | 不得默认为 linear，必须标 `unknown` |
| `min` / `max` | 数据范围 | 未读到时留空，由锚点推导或标 not_reported |
| `label` / `unit` | 轴名 / 单位 | 空串表示未标注 |
| `anchors` | `[{px, value}]` ≥2 个像素-数据值锚点 | 不足 2 个时标定降级为 unknown |
| `tick_values` | 主刻度数据值列表 | 缺失时由渲染器按 min/max/scale 生成 |
| `evidence_id` | 指向 evidence_map 的证据 id | 缺省 ev_axis_<name> |

**标定规则**

- 线性轴：最小二乘 `value = slope*px + intercept`，用锚点残差 RMS 衡量质量。
- log10 轴：先对 `value` 取 `log10` 再线性拟合；锚点值必须 >0。
- **残差容差**：线性轴默认轴跨度 1%；log10 轴默认 0.02 decade。
- **置信分级**（决定 uncertainty/limitations 如何写）：
  - `confirmed`：≥2 个锚点且残差在容差内；
  - `inferred`：≥2 个锚点但残差超容差，或只有 2 个纯视觉读数；
  - `unknown`：锚点不足或 scale=unknown；
  - `not_reported`：材料未记载该轴范围/单位。
- 轴方向（y 轴向下）由锚点自动处理：`py` 大对应小数值即可得到负斜率。

## 3. 曲线追踪

`curves[]` 每项声明一条曲线：

| 字段 | 含义 |
|-|-|
| `id` | 曲线唯一 id（如 c1、c2） |
| `label` | 图例文字，逐字来自原图图例 |
| `color` | RGB 三元组（用于像素匹配） |
| `tolerance` | RGB 欧氏距离容差（默认 40） |
| `bbox` | 追踪像素区域（默认 plot_area） |
| `trace_mode` | `single`（单值 y=f(x)，按 x 分组取中位 y）/ `polyline`（回路/多值，最近邻追踪） |
| `points` | 显式像素点 `[[px,py],...]`；给出则跳过颜色追踪 |
| `style` | `line` / `marker(circle|square|triangle)` / `width` / `marker_size` |
| `evidence_id` / `quote` | 证据互指 |

**追踪约定**

- `single` 模式适合多数科研曲线（每个 x 一个 y）；`polyline` 用于滞回环、
  循环伏安等多值曲线。
- 颜色匹配失败（无像素命中）时：曲线写 `trace="empty"`，不编造数据，并在
  uncertainty 中说明，要求 Agent 换容差或提供显式点。
- 显式点 `points` 是 Agent 用视觉读出的像素点，供无法可靠颜色分割的场景；
  它同样经过标定换算与不确定性估计，不绕过溯源。

## 4. 恢复数据与逐点不确定性

每个点输出 `x, y, ux, uy, px, py`：

```
u = sqrt( quantization^2 + calibration_residual^2 )
```

- **quantization**：0.5 像素量化误差换算到数据单位；线性轴为 `0.5*|slope|`，
  log10 轴为相对误差 `10^(|slope|*0.5)-1`。
- **calibration_residual**：标定锚点残差 RMS；线性轴为数据单位，log10 轴为
  decade，再换算成绝对误差。
- 量化误差只描述像素级来源；**系统性的轴误读**（读错刻度、认错标度）不能
  由 `u` 覆盖，必须写进 `uncertainty` / `limitations` 并标 `inferred/unknown`。

## 5. 证据溯源（图像场景的适配）

科研结论要求逐字溯源；对图像，采用「像素定位 + 图上逐字文本」双锚：

- `locator`：结构化像素定位，如 `{"pixels":[{"px":80,"value":0}], ...}`、
  `{"bbox":[80,40,560,360]}` 或 `{"px":320,"py":280}`。
- `quote`：图上的**逐字文本**（刻度文字、轴标签、图例文字、标题）；纯像素
  无文本时用机器可复核的精确描述符（如 `color=[220,40,40], bbox=[...]`），
  并在 `basis` 标 `pixel`。
- `basis`：`text`（图上有可读文字）/ `pixel`（颜色/位置）/ `ocr`（经 OCR）/
  `vision`（Agent 视觉读数）。`ocr`/`vision` 的结论标「需人工复核」。

## 6. 重绘与降级

- 渲染器以**恢复数据 + 轴信息**为输入，是 `data → SVG` 的纯函数；改数据后
  重跑 `render` 即确定性重绘，同一 spec 重复渲染字节一致。
- SVG 为分层可编辑：文本标签、曲线组、图例均为独立 `<g>`/`<text>`；每条
  曲线带 `data-evidence-id` / `data-source-ref` 与证据互指。
- 导出失败（无渲染器/无字体）时保留 SVG，`export_files` 记 `status=failed`
  + reason，`status=partial`，不伪造 PNG/PDF。
