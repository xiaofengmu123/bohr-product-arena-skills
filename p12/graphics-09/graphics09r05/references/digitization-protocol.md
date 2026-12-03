# 曲线数据恢复算法协议

本文档说明 `scripts/core_impl.py` 的追踪算法与参数语义，供复核与调参。

## 1. 总流程

```
位图 → 背景估计 → 墨迹掩码 → 结构线掩码 → 坐标框 → 刻度 → 标定
                                      ↘ 颜色聚类 → 最近邻分桶 → 列聚合 → 间隙分段 → 数据点
```

## 2. 各步算法与参数

| 步骤 | 函数 | 要点 |
|-|-|-|
| 解码 | `load_image` | PNG（手写 zlib 解码）/BMP/PPM 原生；JPEG/PDF 外部降级；超大图 2× 下采样 |
| 背景 | `estimate_background` | 量化色频次最多的 bin 中心 |
| 墨迹 | `build_masks` | 与背景曼哈顿色差 > `ink_thresh=52` |
| 结构线 | `build_line_mask` | 水平/垂直方向连续墨迹游程 ≥ `max(40, 5% 最大边)` 判为轴/网格线 |
| 坐标框 | `find_frame` | 结构线行/列密度阈值 0.30→0.18→0.08 逐级放宽，取最外层 |
| 刻度 | `find_ticks` | 沿轴向外 2–7px 的短垂直/水平墨迹 |
| 颜色 | `cluster_colors` | 非结构线墨迹按色量化频次贪心取种，`min_sep=48`，最多 8 色 |
| 分桶 | `trace_curves` | 单遍最近邻，`color_radius=110` |
| 序列 | `_series_from_pixels` | 按 x 列聚合 y 均值；同列 y 跨度 >10 记 `multi_valued` |
| 分段 | `_split_by_gaps` | x 缺口 > `max(20, 15% 图宽)` 断开成独立曲线 |
| 质量门 | — | 点数 ≥ `min_points=20` 且 x 跨度 ≥15% 图宽 |

## 3. 标定（像素 → 数据）

线性轴：

```
x_data = xmin + (px - left) / (right - left) * (xmax - xmin)
y_data = ymax - (py - top)  / (bottom - top) * (ymax - ymin)
```

对数轴（`--logx/--logy`，要求区间端点为正）：

```
x_data = xmin * (xmax / xmin) ** ((px - left) / (right - left))
y_data = ymin * (ymax / ymin) ** (1 - (py - top) / (bottom - top))
```

坐标范围 `limits` 优先来自 case/task 文字或人工传入；缺任一端点时降级为
`status="relative"`，数据坐标映射到 0..1 归一化区间，**不改写真实数值**。

## 4. 诚实缺口原则

- 只在图像有像素支撑的 x 列输出 y；跨列不插值、不样条平滑。
- x 方向长间隙断成独立段（曲线被交叉覆盖造成的短缺口会被合并）。
- 多值/环形曲线：`multi_valued=true`，列均值会失真，写 uncertainty 提示人工拆分。
- 覆盖率 = 出点列数 / 图框像素宽度；<0.8 视为存在长间隙或虚线。

## 5. 已知限制与手工覆盖

- 不做 OCR：轴标签/坐标范围须由 case/task 提供，或人工传入 `--xmin/--xmax/...`。
- 不做透视校正、非线性（对数以外）轴、断轴（axis break）。
- 深色网格可能被 `find_frame` 当成图框上/右边界（L 形图）；可人工修正
  `calibration.json` 的 `frame_px` 后重跑 `digitize`。
- 同色多条曲线会合并为一列序列，仅在 x 长间隙处分段；颜色不可分时需人工分色。
- 曲线交叉点归属默认「后绘制色覆盖」，交叉附近 1–2 像素可能错位，已计入 uncertainty。
