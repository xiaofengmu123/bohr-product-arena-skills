# 科研图表读取规则与检查清单

本文件定义图表各元素的读取方法、易错点与证据口径。读取前先读本文件，逐图逐元素对照。

## 1. 坐标轴（读得准）

- **轴类型判别**：先看刻度标签序列——算术等差（差近似相等）是线性轴；几何等比（比近似相等）是对数轴（log10 最常见）。`chartparse.detect_scale` 可辅助判别。
- **双轴判别**：左/右（或上/下）各有一条带刻度的轴时标 `dual_axis=true`，两条轴分别记录，不合并。
- **单位量级**：`chartparse.parse` 解析前缀（m=1e-3、µ/μ/u=1e-6、n=1e-9、k=1e3、M=1e6）。**mV 不等于 V、µm 不等于 mm**，前缀与倍率显式写入 `unit_prefix`，不静默换算。
- **刻度起点与间隔**：记录 `tick_start`（最小可见刻度值）与 `tick_interval`（相邻刻度差，对数轴记 decades）。只从可见刻度读，不脑补范围外刻度。
- **像素标定**：每个轴至少取两个 `(像素, 刻度值)` anchor，`chartparse.calibrate` 做线性/对数回归，参数（slope/intercept）写入 evidence，保证读取路径可复现。像素坐标只需在轴方向单调一致，不必在意原点在左上还是左下。

## 2. 曲线与数据点（提得全）

- 每条可见曲线/系列一个 `series` 条目，图例名逐字引用，颜色/标记/线型记入 `legend`。
- 数据点用 `chartparse.digitize` 从像素转数据坐标，保留 `tick_precision` 建议的小数位，不虚标精度。
- 离散点数量记 `point_count`，若为逐点目测估计标 `point_count_status=estimated`。

## 3. 误差线与显著性（讲得清）

- 误差线方向（`x`/`y`）与数值先记录，再标类型。
- 误差线类型（`sd | sem | ci | range`）**只有**图注、方法或原表明确说明时才标 `direct_read`，否则标 `inferred` 并注明依据，无法判断标 `not_reported`，不默认 SD。
- 显著性标记：`* p<0.05`、`** p<0.01`、`*** p<0.001`、`ns`；p 阈值来自图注/方法才标 `direct_read`，仅凭符号数星推断阈值时标 `inferred`。

## 4. 光谱峰 / 显微比例尺 / 子图

- 光谱峰：峰位（x 值）、峰强（y 值）、强度单位；只提取图中可见峰，不据图推断物质组成。
- 比例尺：量取 `pixel_length` 与标注 `length`+`unit`，计算 `pixels_per_unit`，用于换算显微结构实际尺寸。
- 多子图：逐 panel 读取（a/b/c/d），panel 编号与图例/序列不跨子图错配；`chartparse.cluster_subplots` 可辅助分块。

## 5. 证据与不确定性

- 每条结论带 `locator`（如 `p3.fig1.panela.xaxis`、`p4.table1.r3`）与逐字 `quote`。
- `direct_read` 与 `inferred` 必须区分：图中直接可读、合理推断、无法确定三者不混写。
- 冲突来源两项都记录并标 `source_conflict`。
- 未报告、缺像素、读不出的元素进 `uncertainty` 或 `pending_human`，不编造。

## 6. 常见失败与降级标签

| 现象 | limitations 标签 | 处置 |
|---|---|---|
| 图被裁剪、坐标刻度缺失 | `cropped` / `no_ticks` | 只读可见部分，缺口列 `not_reported` |
| 图例缺失 | `no_legend` | 系列名标 `not_reported`，不猜颜色归属 |
| 单位不明 | `unknown_unit` | 数值照读，单位标 `not_reported` |
| 图像过曝 | `overexposed` | 标 `extraction_failed` 并记人工接管 |
| 曲线重叠 | `overlapping_curves` | 可区分部分照读，重叠区标 `not_reported` |
| OCR 不可用 | `missing_software` | 改用 pdf-text-tool 文字层，降级 partial |
| 扫描件/无文字层 | `scanned` | pdf-render-tool + ocr-tool，标 `source=ocr` |

## 7. 提交前检查（对照评分维度逐条）

- [ ] 每个 output_contract 字段已回填且带单位/精度/误差范围。
- [ ] 每个轴的 scale、tick_start、tick_interval、unit_prefix 有 status。
- [ ] 每系列 points 有 x/y 且标定参数可复现。
- [ ] 误差线方向与类型、显著性 p_level、比例尺换算均已记录或标 not_reported。
- [ ] 每条数值有 locator+quote；冲突已双记并标 source_conflict。
- [ ] 缺口进 uncertainty/pending_human，未编造；limitations 非空时 status=partial。
- [ ] `python3 -B scripts/main.py --verify ...` 退出码 0。
