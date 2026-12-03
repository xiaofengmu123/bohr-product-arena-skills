# 字段定义与误差口径（field_spec）

本文件定义 `result.json` 与 `figures.json`/`series_*.csv`/`tables.csv` 的字段语义、证据定位语法与误差口径，供 Agent 填写与复核时统一口径。

## 1. result.json 顶层字段

| 字段 | 类型 | 语义 |
|---|---|---|
| `case_id` | string | 来自 case.json，唯一标识本案例 |
| `status` | enum | `ok`（全部完成）/ `partial`（部分完成，注明限度）/ `insufficient_evidence`（材料不足）/ `input_error`（输入契约损坏） |
| `artifacts` | object | 主产物路径映射，如 `{"report":"report.md","series":"series_1.csv","tables":"tables.csv"}` |
| 契约字段 | 按 output_contract | case.json `output_contract` 的每个键原样回填到顶层，缺值 `null`/`[]` |
| `sources` | array | 证据表，每项 `{locator, quote, page?, type?}` |
| `uncertainty` | object | `{not_reported:[], conflicts:[], low_confidence:[]}` 三个数组 |
| `pending_human` | array | 需人工接管的位置与原因 |
| `change_log` | array | `[{t, action, note}]`，每次落盘与改动按时间追加 |
| `errors` / `degradations` / `limitations` | array | 异常、降级与限制，不得留空产物 |
| `runtime` | object | 工具名、版本、启动时间等工程信息 |

## 2. 证据定位语法（locator）

- 图：`fig{N}.panel_{L}.{element}[.detail]`，例如 `fig1.panel_b.y_axis`、`fig1.panel_b.series_2.point[3]`、`fig1.panel_a.scale_bar`。
- 表：`tab{N}.r{C}.c{C}`（行列）、`tab{N}.head[1]`（表头层级）、`tab{N}.footnote[1]`（脚注）。
- 可加 `page`（来源页码，若材料含 PDF）与 `type`（`figure`/`table`/`text`）。
- `quote` 必须是图面/表格的**逐字文本**（坐标轴标签、刻度值、图例标签、题注、单元格原文），或数值换算所用刻度锚点（如 `anchors=[(100px,0),(500px,100)]`）。

## 3. 字段状态四态

- `reported`：图/表中有直接证据。
- `not_reported`：图中未给出（写入 `uncertainty.not_reported`，不猜测）。
- `source_conflict`：两来源不一致，两项都记录并标 `source_conflict`（写入 `uncertainty.conflicts`），不静默择一。
- `extraction_failed`：读不出（过曝、裁剪、无文字层、乱码），标原因与人工接管位置。

## 4. 读图结果（figures.json）字段

- `figure_id` / `caption`（逐字题注）/ `panel_layout`（`rows×cols`）/ `panels[]`。
- 每个 panel：`panel_label`（a/b/c）、`axes[]`、`series[]`、`annotations[]`、`scale_bar`、`limits[]`。
- 每个 axis：`name`、`scale`（`linear`/`log`/`dual`）、`unit`、`tick_start`/`tick_end`/`tick_step`/`ticks[]`（逐字刻度值）、`label_quote`。
- 每个 series：`name`（图例标签逐字）、`color`/`line_style`/`marker`、`points[]`（每点 `{x,y,x_unit,y_unit,error?}`）、`peaks[]`（`{position, intensity, unit}`）、`y_axis`（双轴时 left/right）。

## 5. 数据产物（series_*.csv）口径

- 列：`series, x, y, x_unit, y_unit, y_error, error_type, reading, locator`。
- `reading`：`direct`（图中直接可读）/ `inferred`（标定插值/外推）/ `undetermined`（无法确定）。
- 数值保留有效数字；误差列注明 `sd`/`sem`/`ci95`/`range`，未标注的误差记为 `not_reported`。

## 6. 坐标标定口径（calibration.json）

- 每轴记录：`scale`、`unit`、锚点 `anchors[]`（像素+刻度值，逐字）、拟合 `intercept`/`slope`、`n_anchors`、`max_resid`（最大残差）。
- 线性轴：`value = intercept + slope * pixel`；对数轴：`value = 10^(intercept + slope * pixel)`。
- 像素坐标约定：x 向右、y 向下，原点在左上角，与视觉模型报告一致；y 轴向下不影响换算（斜率自动为负）。
- 锚点必须 ≥2 个且像素位置互异；否则标 `calibration_failed`，不强行外推。
- 双轴图：left/right 两套 y 轴分别标定，series 的 `y_axis` 标明归属。

## 7. 表格还原口径（tables.csv）

- 逐行逐列还原，保留表头层级、合并单元格（用空延续或 `(merged)` 标注）、单位行与脚注。
- 单元格只回填原文；推断值标 `inferred`，未报告标 `not_reported`。

## 8. 单位与量级核对

- 单位按图面逐字读，不转换量级再写原值；若换算，保留原始读值与换算结果并注明。
- 易错对照：mV≠V、nm≠μm、ng/mL≠μg/mL、log 轴刻度间距≠线性间距。任何换算必须写入 `uncertainty` 或字段旁注。
