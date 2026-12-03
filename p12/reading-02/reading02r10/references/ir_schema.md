# 中间表示字段定义（FigureIR / TableIR / Claim / Source）

本文件定义 `result.json` 中核心产物的字段口径，供 Agent 填值与评审复现。所有 IR 均可由
`scripts/core_impl.py` 中的 dataclass 与 `validate_*` 函数校验，并可经 `to_dict` 序列化。

## 1. FigureIR（一张原图）

| 字段 | 类型 | 含义 |
|---|---|---|
| `figure_id` | str | 图编号，如 `Fig. 2`；必填 |
| `type` | str | `single` / `multipanel` / `unknown` |
| `n_panels` | int | 子图数 |
| `panels` | Panel[] | 子图列表 |
| `caption` | str | 图注逐字原文 |
| `source_locator` | str | 图片在材料中的定位 |

### Panel

| 字段 | 类型 | 含义 |
|---|---|---|
| `panel_id` | str | 子图编号 `a/b/c...`；必填 |
| `type` | str | `line`/`scatter`/`bar`/`box`/`spectrum`/`micrograph`/`heatmap`/`other` |
| `axes` | Axis[] | 坐标轴（x、y，双轴含 `y2`） |
| `series` | Series[] | 系列（曲线/数据组） |
| `significance_markers` | SignificanceMarker[] | 显著性标记 |
| `scale_bar` | ScaleBar | 比例尺（显微图必填） |
| `legend` | LegendEntry[] | 图例条目（label + visual 视觉描述） |
| `caption_ref` | str | 关联图注/正文位置 |
| `locator` | str | 本子图定位 |

### Axis

| 字段 | 类型 | 含义 |
|---|---|---|
| `role` | str | `x` / `y` / `y2` |
| `label` | str | 轴标签逐字原文 |
| `unit` | str | 单位逐字原文（如 `mV`） |
| `scale_type` | str | `linear` / `log` / `dual` / `unknown` |
| `tick_start` / `tick_step` / `tick_end` | float | 刻度起点 / 间隔 / 终点 |
| `tick_labels` | str[] | 刻度标签逐字 |
| `range_min` / `range_max` | float | 轴量程 |
| `locator` / `quote` | str | 定位与逐字证据 |

`scale_type` 用 `core_impl.py classify --ticks ...` 判读：等差→`linear`，等比→`log`，
双 y 轴在 `axes` 中同时出现 `y` 与 `y2` 并标 `dual`。单位量级用 `unit --unit` 归一化，
防止把 `mV` 读成 `V`。

### Series / DataPoint

| 字段 | 含义 |
|---|---|
| `series_id` | 系列标识（如 `WT`、`KO`） |
| `label` / `visual` | 图例标签 / 视觉描述（颜色+线型+标记） |
| `data_points` | DataPoint[]：`x/y/x_err/y_err` |
| `n_points` | 数据点个数 |
| `trend` | `increasing`/`decreasing`/`plateau`/`unimodal`/`oscillating`/`unknown` |
| `peak_positions` | 峰位/峰强数组（光谱图） |
| `locator` / `quote` | 溯源 |

数据点坐标经 `calibrate`/`logcal` 从像素反推时，把标定锚点写进对应 `Axis` 的
`tick_start/tick_end`，使读取路径可复现。

### 其他图元

- `SignificanceMarker`：`pairs`（比较的两组）、`symbol`（`*`/`**`/`***`/`ns`）、`p_value`、`locator`/`quote`。
- `ScaleBar`：`length_px`、`physical_value`、`unit`、`locator`/`quote`；按比例尺换算实际尺寸时写明算式。
- `LegendEntry`：`label` + `visual`，用于系列与图例自动匹配。

## 2. TableIR（一张原表）

| 字段 | 含义 |
|---|---|
| `table_id` | 表编号，如 `Table 1` |
| `header_rows` | 表头行（二维） |
| `rows` | 数据行（二维） |
| `columns` | Column[]：`index`/`header`/`unit` |
| `n_rows` / `n_cols` | 行列数，须与 rows 一致 |
| `locator` / `quote` | 表定位与逐字证据 |

表格来自 PDF 时用 pdf-text-tool 提取；单元格归属以列头对齐为准，合并单元格与跨行标注
`note`。

## 3. Claim（证据声明）

| 字段 | 含义 |
|---|---|
| `field` | 对应 output_contract 的字段名或结论名 |
| `value` | 结论值（数值带单位与精度） |
| `evidence_class` | `direct_read` / `inferred` / `not_determined` / `not_reported` |
| `method` | 读取方法（`axis_tick_calibration`/`legend_match`/`table_cell_read`/...） |
| `locator` / `quote` | 逐字定位与原文 |
| `confidence` | `high` / `medium` / `low` |

`direct_read` 与 `inferred` 必须带非空 `locator`+`quote`（`validate_claim` 强制）。

## 4. Source（证据来源）

`{locator, quote, page?, type?}`。`locator` 采用 `fig<图号>.panel_<子图>.<图元>` 与
`table<表号>.r<行>c<列>` 风格；`quote` 必须是材料中的逐字原文，不得改写。

## 5. 读数助手速查

```bash
python3 -B scripts/core_impl.py classify --ticks 0,10,20,30      # linear
python3 -B scripts/core_impl.py classify --ticks 1,10,100,1000   # log
python3 -B scripts/core_impl.py calibrate --px 50 --p1 0 --v1 0 --p2 100 --v2 100
python3 -B scripts/core_impl.py logcal --px 50 --p1 0 --v1 1 --p2 100 --v2 100
python3 -B scripts/core_impl.py unit --unit mV                   # 1e-3 V
```
