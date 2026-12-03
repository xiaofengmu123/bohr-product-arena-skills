# 自检清单、降级矩阵与读图错误分类

本文件是可复用规范：新图表可套用同一清单与口径，沉淀为可分享的题集/评分表。

## 1. 交付前自检（对照评分维度）

### 读得准（轴与单位）
- [ ] 每根轴已判 `scale_type`（线性/对数/双轴），对数轴未写成线性轴。
- [ ] 刻度起点、间隔、终点已记录；双 y 轴左右两套刻度分别记录。
- [ ] 单位量级经 `unit --unit` 核对，mV/µV/nM 等前缀未漏读、未错位。
- [ ] 轴标签与刻度标签均为逐字原文（进 `quote`），非转述。

### 提得全（图元还原）
- [ ] 每条曲线/数据组都有 series_id，并与图例 visual 匹配。
- [ ] 数据点、误差线（x_err/y_err）、峰位/峰强、显著性标记、比例尺、子图编号齐全。
- [ ] 非数据元素（图例框、标题、注释、网格）未混入数据点。

### 讲得清（证据分级）
- [ ] 每个趋势/统计结论都标 `direct_read` / `inferred` / `not_determined`。
- [ ] 图中无证据支撑的结论不写成事实，降为 `not_determined` 或 `inferred`。

### 交得出（结构化输出）
- [ ] 数值带单位、精度与误差范围；CSV 已导出（`export_series_csv`）。
- [ ] 像素→数据坐标的标定锚点已写入 Axis，读取路径可复现。

### 可核验与诚实
- [ ] 每个 Claim 有 locator+quote；conflicts 两端都记录。
- [ ] 未给像素的图注、无文字层扫描图已列 `not_reported`/`pending_human`，未构造。
- [ ] 结果状态四态之一：`ok`/`partial`/`insufficient_evidence`/`input_error`。

### 运行稳定性
- [ ] `scripts/selftest.py` 全部 PASS（退出码 0）。
- [ ] `main.py --help`、`core_impl.py --help` 退出码 0。
- [ ] 空输入 / 坏 JSON / 缺输入三态各降级为合法 result.json。

## 2. 降级矩阵

| 场景 | status | 处置 |
|---|---|---|
| 空输入目录 | `insufficient_evidence` | not_reported 列缺口，不编造 |
| 缺 case.json（有材料） | `insufficient_evidence` | 契约字段退为 `answer` |
| case.json 坏 JSON/坏编码 | `input_error` | errors 记录，继续处理其余材料 |
| 输入目录不存在 | `input_error` | 写最小合法产物 |
| 无坐标刻度 | `partial` + limitation `no_ticks` | 标定用图注/正文数值，标注低置信 |
| 图被裁剪 | `partial` + `cropped` | 只读可见部分，列缺口 |
| 图例缺失 | `partial` + `no_legend` | 系列以颜色/符号描述，标低置信 |
| 单位不明 | `partial` + `unit_unclear` | 值保留但 unit=null，列 pending_human |
| 图像过曝 | `partial` + `overexposed` | 只读可辨图元 |
| 曲线重叠 | `partial` + `overlap` | 标 low_confidence，列冲突可能 |
| 缺软件（OCR 等） | `partial` + `missing_software` | 用可用部分，诚实降级 |
| 写盘失败 | 最小合法产物 | 至少 case_id+status+limitations |

## 3. 读图错误分类（复用口径）

- `axis_misread`：对数当线性、双轴当单轴、刻度起点/间隔错。
- `unit_magnitude_error`：mV 当 V、µM 当 mM 等量级错。
- `series_mismatch`：系列与图例错配、跨子图串号。
- `element_omission`：误差线、显著性标记、比例尺、子图编号漏提。
- `non_data_contamination`：把标题/注释/图例当数据点。
- `unjustified_inference`：图中无证据却写成事实结论。

每个已识别的错误类型都应在 `result.json` 的 `limitations` 或对应 Claim 的 `note` 中标注，
便于评审定位“更准、更全”的增益边界。
