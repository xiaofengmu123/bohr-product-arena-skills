# 图面语法：样本计数柱状图与误差线

本文件定义 `figure_model.json` 的图面语义与渲染规则，是「改数据重绘」的语法依据。
渲染器只读 `figure_model.json`，不读原始材料；任何图面改动都应落到 model 后重跑 render。

## 1. 坐标系统

- `axes.x`：分类轴。`categories` 为有序组别列表，渲染时按此顺序等距排布柱。
- `axes.y`：数值轴。`min`/`max` 可显式给定，否则渲染器自动取「全部 value ± error」的包络并向上留 20% 头空间；柱状图默认 `min=0`，仅当数据含负值时放开下界。
- `axes.y.unit`：单位；渲染时并入 y 轴标签为 `label (unit)`。缺失则不写单位，不得臆造。

## 2. 序列与柱

- `series` 为数组，每个序列含 `id`、`label`（多序列图例用，单序列可为 null）、`color`、`data`。
- 每个 `data` 元素代表一根柱：`category`（必须属于 `axes.x.categories`）、`value`（计数/均值）、`n`（样本量，可空）、`error`/`error_lo`/`error_hi`（误差，见 §3）、`evidence_id`。
- 单序列：每类一柱居中；多序列：同类内分组并排，图例由 `legend` 数组驱动，与 series 同源。
- 调色板固定有序（`#1f77b4` 等 8 色），保证重复运行颜色一致。

## 3. 误差语义（本任务的硬约束）

- 三种误差不可混用：`sd`（标准差，描述样本离散）、`sem`（标准误，SD/√n，用于推断均值）、`ci`（置信区间，描述对真值的把握）。**判定唯一依据是来源列名/原文，不得根据数值大小反推。**
- 对称误差：`error` 为半宽，误差线为 `value ± error`。
- 非对称误差：`error_lo`/`error_hi` 为上下半宽，误差线为 `value - error_lo` 到 `value + error_hi`；上下界不倒置。
- 误差类型未标明时，`error_type=unspecified`，必须在 `uncertainty` 提示人工确认，不得默认当作 SEM。
- 无误差列时 `show_error=false`，图不画误差线；`n=1` 或代表性实验场景应按原文不画推断性误差线。

## 4. 标注与图例

- `show_n`：有 n 列时在误差线上方标注 `n=X`（斜体）。n 缺失不标注。
- `show_values`：柱上方标注数值（≤24 根柱时默认开启）。
- `show_error`：有误差数据时画竖线与上下横帽（帽宽 = 柱宽 × 0.28）。
- 图例仅多序列时出现，内容与 `legend` 数组一一对应；单序列不画冗余图例。

## 5. 可溯源图元

每根柱、每条误差线、每个 n 标注都携带 `data-evidence-id` 与 `data-source-ref`，指向 `evidence_map.json` 中的证据 id 与来源文件。审阅者可据此机器复核「图 → 证据 → 原始逐字行」的闭环。

## 6. 分层与导出

SVG 按语义分层：`grid`、`axes`、`bars`、`errorbars`、`annotations`、`x-category-labels`、`legend`，便于在矢量编辑器中单独显隐或改标签。导出只做栅格化/矢量化转换，不改变图面语义；导出失败时保留 SVG 源文件并如实记录。
