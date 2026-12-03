# 字段定义与证据规范（field_schema）

本文件是 `result.json` 的字段口径，Agent 在阶段 2 回填时必须遵守；字段名保持英文键、值内容按题目语言书写。

## 1 顶层信封字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 来自 case.json，缺失时为 `null` |
| `status` | enum | `ok` / `partial` / `insufficient_evidence` / `input_error`，诚实标注 |
| `sources` | array | 证据数组，每项见第 2 节 |
| `uncertainty` | object | 见第 3 节 |
| `pending_human` | array[string] | 需要人工接管的位置与原因 |
| `change_log` | array | `{ts, action, detail}`，每次写盘前追加 |
| `errors` | array[string] | 解析/IO 错误 |
| `degradations` | array[string] | 主动降级记录（跳过大文件等） |
| `runtime` | object | `{start_ts, end_ts, tools[]}`，运行轨迹 |
| `limitations` | array[string] | 见第 5 节词表 |
| `contract` | object | output_contract 原样快照，供逐键审计 |

契约键逐字复制到顶层；契约值非 null 的占位（`[]`/`{}`/`""`）原样保留待回填。信封保留键集合固定为上述 11 个键，契约键与保留键同名时其原值只保留在 `contract.<键>`。

## 2 sources 条目与 locator

```json
{"locator": "fig1.left_axis.tick(3)", "quote": "0.1", "page": null, "type": "axis_tick", "series": "A"}
```

- `locator` 必填，形如 `fig1.panel(b)`、`fig1.legend`、`fig1.x_axis.tick(2)`、`fig1.series(A).p4`、`fig1.scale_bar`、`table1.r4.c2`、`p3.para2`。
- `quote` 必填，为原图/原表/原文的逐字片段（轴标签、刻度数字、图例文字、单元格值），不得改写。
- `type` 建议填：`axis_label / axis_tick / unit / legend / series / data_point / error_bar / significance_mark / scale_bar / panel_label / caption / table_cell / table_header`。
- 数字化出的数值如果来自像素标定，`quote` 用标定锚点逐字刻度，并在 `locator` 标注 `px=...,calibrated`。

## 3 uncertainty 分类

| 键 | 含义 | 条目形态 |
|---|---|---|
| `not_reported` | 材料未给出 | `{field, locator, detail}` |
| `conflicts` | 两处来源不一致 | `{field, locator, quote_a, quote_b, detail}` 并标 `source_conflict` |
| `low_confidence` | 读数模糊但给出估计 | `{field, locator, estimate, detail}` |
| `extraction_failed` | 应读但读不出 | `{field, locator, detail}` |

冲突信息不隐藏、不静默择一；无法判断的内容不写成事实。

## 4 字段状态四态

每个契约字段（或契约内子字段）须标注其一：

- `reported`：有逐字证据支撑；
- `not_reported`：材料未提供，已列缺口；
- `source_conflict`：多来源不一致，双方都记录；
- `extraction_failed`：应读但图像/表格损坏、裁剪或工具不可用。

## 5 limitations 词表

`scanned`（扫描件无文字层）、`image_table`（图片型表格）、`garbled_font`（乱码字体）、`encrypted`（加密 PDF）、`missing_software`（OCR/渲染等不可用）、`no_scale`（无坐标刻度）、`crop`（图被裁剪）、`legend_missing`（图例缺失）、`unit_unknown`（单位不明）、`overexposure`（过曝）、`curve_overlap`（曲线重叠）、`no_pixel_access`（无像素通道）。

## 6 证据强度与结论分级

- 动词按证据强度：确证用「表明/证实」，初步用「初步表明」，预期用「有望」；禁用「革命性/颠覆性」等无证据词。
- 结论三级：`directly_readable`（图中直接可读）、`inferred`（合理推断，写明前提）、`undetermined`（无法确定，列缺口）。
- 数值口径：坐标轴值带单位（区分 mV 与 V、µ 与 m），数字化值给出精度（有效位）与误差范围（误差线/残差），来源为标定的注明标定残差。
