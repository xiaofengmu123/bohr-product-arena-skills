# 曲线数据恢复方法（可说明、可复核）

本文给出「曲线图片 → 数据点 → 可编辑重绘」的确定性方法。每一步的中间产物
写入 `/app/work/`，关键参数与残差必须写回 result.json 的 provenance/uncertainty。

## 1. 轴系标定（calibration）

1. 定位绘图框：找最长的水平/垂直轴线或框线；若坐标轴为浅色/虚线，用边缘检测
   后取包围盒。
2. 读刻度标签得到数据范围 `xmin/xmax/ymin/ymax` 与单位；刻度标签缺失时用
   已知刻度间距推断，并写入 uncertainty。
3. 判断线性/对数：线性坐标刻度等距；对数坐标每 10 倍刻度等距。不得凭坐标值
   猜尺度。
4. 用至少两个已知刻度像素点求映射：
   - 线性：`x_data = a0 + a1*px`，`y_data = b0 + b1*py`（注意图像 y 轴向下）。
   - 对数：`log10(x_data) = a0 + a1*px`。
   用全部可辨识刻度做最小二乘，记录残差 RMS（像素）与换算后的数据误差。

产物：`/app/work/calibration.json`，至少含 `axes`、`scale`、`ticks`（像素+标签）、
`affine`（系数）、`residual_px`、`xmin/xmax/ymin/ymax`、`unit`。

## 2. 曲线追踪（tracing）

1. 按颜色分层分割：对每支曲线的颜色做距离聚类（抗锯齿像素取最近类）；多曲线
   颜色接近时用连通性/起始端点辅助区分，区分不清不强行分，记 uncertainty。
2. 沿 x 单调方向排序像素，合并同一 x 的重复 y（取均值/中位数），得到有序路径；
   出现折返（同一 x 多个分支）时按误差带抽稀并保留分支。
3. 像素 → 数据坐标映射（复用标定参数）。
4. 抽稀：在误差阈值（如 1 个标定残差）内保留最少点，保证形状不失真；保存原始
   追踪点与抽稀后点的点数。

产物：`/app/work/points.csv`，列 `curve_id,x,y,color,px_x,px_y,source`。

## 3. 可编辑重绘（render）

- 生成分层 SVG：`axes` 层（刻度/标签/单位）、`curves` 层（矢量 path，逐曲线）、
  `legend` 层（图例与曲线同源，颜色/标记逐项一致）。
- 生成绘图脚本 `plot.py`：只读 `points.csv` 重绘；改 CSV 可复跑，输出相同结构。
- 导出 PNG（≥150 dpi）与 PDF；导出失败时保留 SVG 与 CSV，export_files 记
  failed+reason，不伪造。

## 4. 误差与溯源

- 每个恢复点带源图像路径与像素坐标（px_x,px_y）；标定角点/刻度给像素坐标；
  文本（轴标签/图例/单位/标题）给 locator + 逐字 quote。
- 数值误差三来源：标定残差、追踪像素量化（±0.5 px 折算数据单位）、抽稀误差。
  三者合并为每支曲线的误差上界，写入 uncertainty。
- 证据状态五态：`confirmed`（quote/像素支持）、`inferred`（合理推断，notes 写推理）、
  `pending_human`、`conflict`（两来源不一致都记录）、`not_reported`（显式负向）。

## 5. 退化路径

- 无 numpy/matplotlib/PIL：PNG/BMP/GIF 用 `scripts/main.py pngdecode`（标准库
  解码 8-bit PNG）做像素层追踪；JPEG/PDF 无法纯标准库解码时如实记 degradation。
- 图像缺失/刻度不可辨/曲线重叠：写 uncertainty + pending_human，status 不置 complete。
