# 图表结构化结果与中间文件 Schema

本文件定义 Agent 在工作目录 `/app/work/` 下写出的两个中间产物
`analysis.json` 与 `evidence.json` 的字段，以及标定说明。`main.py finalize`
只做确定性合并，不要求它理解字段含义；字段口径由本文件与 SKILL.md 约束。

## 1. 坐标约定与 locator

- 图像像素原点在左上角：x 向右增大，y 向下增大。因此正常向上的 y 轴在
  `value = slope * pixel + intercept` 中斜率为负。
- 刻度读取：沿坐标轴方向量取刻度标签对应的像素位置；把“刻度数值”与
  “像素位置”成对记录，交给 `scripts/calibration.py` 做最小二乘标定。
- locator 用于把每个数值指回原图位置，建议分层命名，例如：
  - `fig1`（整图）、`fig1.x_axis`、`fig1.y_axis`、`fig1.legend`
  - `fig1.series_S1`、`fig1.panel_b`、`fig1.scale_bar`、`fig1.caption`
  - 表格：`tab1.r3c2`（第 3 行第 2 列）、`tab1.header`
  - 需要像素框时写 `fig1@px:120,80-340,220`（左上-右下）。

## 2. `analysis.json`（Agent 的分析草稿）

顶层字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `contract` | object | 按 case.json `output_contract` 的键原样填值；缺值给 `null`。`finalize` 原样复制到 result.json 顶层 |
| `chart` | object/null | 单图或组合图的结构化结果，见下 |
| `tables` | array | 全部原表的结构化结果，见下 |
| `conclusions` | array | 关键结论列表，见下 |
| `uncertainty` | object | `not_reported` / `conflicts` / `low_confidence` / `gaps` 四个数组 |
| `pending_human` | array | 需人工复核的事项（含 locator 与原因） |

### 2.1 `chart`

| 字段 | 说明 |
|---|---|
| `chart_id` | 图号，如 `Fig. 1` 或子图 `Fig. 1b` |
| `chart_type` | `line` / `scatter` / `bar` / `box` / `spectrum` / `image` / `multi-panel` |
| `subplot_count` | 子图数量；多子图时用 `panels` 逐子图给 |
| `axes` | 见 2.3 |
| `series` | 见 2.4 |
| `elements` | 见 2.5 |
| `scale_bar` | 显微图用：`{length_value, unit, pixel_length, ratio}` |
| `caption_quote` | 图注逐字原文（有则给） |
| `basis` | 每项结论标注 `read`（图中直接可读）/ `inferred`（合理推断）/ `unknown`（无法确定） |

### 2.2 `tables`（每项）

`table_id`、`caption_quote`、`columns`（表头列表）、`rows`（二维数组，
逐字单元格文本）、`notes`（表注）、`evidence`（locator+quote）。

### 2.3 `axes`

x / y 各含：`label`（逐字）、`unit`（从标签或刻度读出，缺则 `not_reported`）、
`type`（`linear` / `log` / `dual` / `none`）、`range`（`[min,max]` 或 null）、
`tick_start`、`tick_step`、`ticks`（`[{value,pixel}]`，供标定）、
`calibration`（`calibration.py` 输出的该轴结果，可后补）、`basis`。

### 2.4 `series`（每项）

`id`、`legend_label`（逐字）、`color` / `marker`（有则给）、
`points_px`（像素点 `[x,y]` 列表）、`points_data`（标定后的数据点）、
`error_bars`（`[{x, y, err_minus, err_plus, axis}]`）、`trend`、
`basis`（`read` / `inferred`）。

### 2.5 `elements`（图中非数据元素，逐项记 locator+quote）

`error_bars`、`significance_marks`（如 `*`、`ns`、`p<0.05`）、`peaks`
（光谱峰位与峰强）、`annotations`、`subplot_labels`（`a/b/c`）、
`missing_elements`（图注提到但无像素的部分，明确列缺口）。

### 2.6 `conclusions`（每项）

`id`、`statement`、`kind`（`read` / `inferred` / `unknown`）、
`evidence`（`[{locator, quote}]` 数组）。

## 3. `evidence.json`

顶层为数组，每项：

```json
{"locator": "fig1.y_axis", "quote": "1, 10, 100", "page": null, "type": "axis_tick"}
```

- `quote` 必须是材料中的逐字片段（刻度文本、图注、表单元格）；无法逐字给时
  写 `null` 并把该项列入 `uncertainty`，不得自造原文。
- 同一指标两个来源不一致：两条都记，且把该指标列入 `uncertainty.conflicts`
  并标注 `source_conflict`。

## 4. `calibration.py` 输入 spec

```json
{
  "axes": {
    "x": {"type": "linear", "ticks": [{"value": 0, "pixel": 0}, {"value": 10, "pixel": 100}]},
    "y": {"type": "log",   "ticks": [{"value": 1, "pixel": 100}, {"value": 10, "pixel": 50}, {"value": 100, "pixel": 0}]}
  },
  "series": [{"id": "S1", "points_px": [[50, 50]]}]
}
```

调用：`python3 -B scripts/calibration.py --spec /app/work/calib.json --out /app/work/calib_report.json [--csv /app/output/series.csv]`。
线性轴按 `value = s*pixel + c` 拟合；对数轴按 `log10(value) = s*pixel + c`。
r²<0.999 或最大相对误差 >5% 时该轴标 `valid=false`，不得用于正式读数。
