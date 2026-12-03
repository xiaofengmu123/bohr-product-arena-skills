# 曲线数字化协议（digitization-protocol）

本协议把「位图曲线 → 结构化数据 → 可编辑重绘」拆成可复核的步骤，供 Agent 在
隐藏案例上执行。核心原则：**先标定坐标轴，再按曲线采样，每一条曲线、每个采样
点都能指回图像区域与读数**；不确定的读数不硬造。

## 1. 输入发现

- 扫描 `/input/`，识别 `case.json`、`task.md` 与材料文件（PNG/JPG/TIFF/BMP/WebP/
  GIF/PDF/CSV）。不要假设固定文件名。
- 先读 `case.json` 的 `output_contract`：结果 `result.json` 必须**原样回填其中
  全部键**（未知键不删、不改名、缺值先置 `null`）。
- 图像优先用原始分辨率读；单文件超 20MB 跳过并记录。

## 2. 坐标轴标定（calibration）

对每个绘图面板建立「像素轴 → 数据轴」映射。图像坐标系以**左上角为原点**、
x 向右、y 向下；像素坐标取整数或半像素。

- 每个轴取两个已知标定点：`p0`/`p1` 是像素坐标，`v0`/`v1` 是对应的数据值
  （从轴刻度读数而来）。
- `scale` 区分 `linear` 与 `log`。判定对数轴：刻度呈 1/10/100 或 10^0/10^1/10^2
  等倍增长，或刻度线间距在数据上等比。
- 线性映射：`v = v0 + (v1-v0)·(p-p0)/(p1-p0)`。
- 对数映射：`v = v0·(v1/v0)^((p-p0)/(p1-p0))`（要求 v0,v1>0）。
- y 轴方向自动由 p0/p1 与 v0/v1 决定，无需单独设「翻转」：若图上 y 向上增大，
  则 p0（下）对应小 v、p1（上）对应大 v。
- 记录轴的 `label`、`unit` 与已知刻度 `ticks`（供重绘时复用原图刻度）。

标定至少验证三个检查点：任取一个已知刻度，用映射反算，误差应在合理范围
（线性轴 < 半个数据刻度；对数轴 < 0.1 个 decade）。偏差过大说明标定点取错，
回到原图重新读。

## 3. 逐曲线采样（points_px）

- 逐条曲线采样，写成 `points_px: [[px, py], ...]`（像素坐标）。
- 每条曲线都要有 `id`、`label`（图例原文）、`color`、`marker`、`linestyle`，
  并附 `evidence`：
  - `locator`：曲线在图中的位置（如「左上角蓝色曲线」「图 2 面板 B 红色虚线」）。
  - `quote`：图例或轴标签的逐字原文（如「Control」）。
  - `basis`：`pixel_reading`（目视读像素）、`ocr`（文字识别）、`vision` 等。
  - `status`：`confirmed`（读数明确）/ `inferred`（推断）/ `pending_human`。
- 采样密度：沿曲线等间隔或按曲率加密，关键拐点、极值点必须包含；直线段可稀、
  弯曲段加密。
- 误差棒/散点：有误差棒时另记 `errors` 数组（上下界像素），散点图的每个符号
  中心作为一个点。误差棒无法可靠读数时标 `not_reported`，不编造。

## 4. 误差传播

读数按半像素（`pixel_uncertainty_px`，默认 0.5）估记。`transform` 把该误差经
标定映射成每个点的 `u_x`/`u_y`：

- 线性轴：`u_v = |v1-v0|/|p1-p0| · u_px`。
- 对数轴：`u_v = v·ln(v1/v0)/|p1-p0| · u_px`。

`u_x`/`u_y` 是数字化精度下限，不代表真实测量误差；写入 `uncertainty` 并说明。

## 5. 多面板与特殊布局

- 每面板一套标定；`calibration` 支持 `panels` 数组，每项带面板裁剪框与自己的
  `x_axis`/`y_axis`。单面板图可省略 `panels`。
- 双 y 轴：左右两轴分别标定，曲线注明 `y_axis: "left"|"right"`。
- 断裂轴 / 非等距刻度：无法用两点线性映射描述时，标 `pending_human`，只交付
  像素采样，不伪装成可重绘数据。

## 6. 重绘与交付

- `transform` 产出 `recovered_data.json`（含标定、逐点 x/y/u_x/u_y）。
- `render` 由该 JSON 驱动，生成 `figure.svg`（矢量、可编辑文本）与
  `recovered_data.csv`（可编辑数据）。图例、曲线、坐标轴**同源于 series**，
  改数据重跑 render 即可重绘。
- `export` 生成 PNG/PDF；无渲染器时保留 SVG 并诚实标注失败。
- 终版 `result.json` 的 `status`：数据完整且可重绘 → `complete`；有缺口 →
  `partial`；无法标定/无图像 → `failed` 或 `insufficient_evidence`。
