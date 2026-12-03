# 图表解析字段与证据规范

本文件是 `sci-figure-reading` 的结构化结果模型与证据约定，供执行时逐字段对齐与复核。

## 1. 图表结构化模型（`figure`）

```json
{
  "figure": {
    "source_file": "fig.png",
    "kind": "line|scatter|bar|box|spectrum|microscopy|heatmap|other",
    "n_subplots": 1,
    "subplots": [
      {
        "id": "a",
        "panel_label": "A",
        "caption": "图注逐字文本",
        "region": {"x0": 0, "y0": 0, "x1": 0, "y1": 0},
        "axes": {"x": {}, "y": {}, "y2": {}},
        "series": [],
        "error_bars": [],
        "significance_marks": [],
        "scale_bar": null,
        "annotations": []
      }
    ]
  }
}
```

### 1.1 轴（axis）
- `label`、`unit`：逐字保留，单位不明写 `unit_unknown`，不自行换算量级。
- `scale`：`linear | log | dual`（双轴时主副轴分别记录）。
- `direction`：`x | y | y2`。
- `tick_min` / `tick_max` / `tick_step`：从可见刻度读得；读不到给 `null`。
- `anchors`：`[{"value": v, "pixel": p}]`，标定用的刻度像素锚点。
- `calibrate`：由 `scripts/calibrate.py` 输出的 `slope / intercept / max_abs_rel_err`。

### 1.2 系列与数据点（series / data_points）
- `series`：`id`、`label`（图例/线名逐字）、`color`、`marker`、`source`（`legend|line|bar|annotation`）。
- `data_points`：每项 `{x, y, x_unit, y_unit, confidence, locator, quote}`。
- `confidence` 三态：`direct_read`（图中直接可读）、`inferred`（合理推断）、`undetermined`（无法确定）。

### 1.3 误差线与显著性
- `error_bar`：`series_id`、`direction`（`horizontal|vertical|both`）、`stat`（`sd|se|ci|range|minmax`）、`value`、`asymmetric`（布尔）。
- `significance_mark`：`between`（两组名）、`symbol`（`*|**|***|ns|#`）、`p_threshold`、`locator`。

### 1.4 比例尺与注释
- `scale_bar`：`pixel_length`、`real_length`、`unit`、`magnification`；按比例尺换算实际尺寸时另附计算式。
- `annotations`：峰位、峰强、箭头、文字标注，逐项带 locator。

## 2. 原表模型（`tables`）

```json
{
  "tables": [
    {
      "source": "table1.png|table.docx|p3",
      "caption": "表题逐字文本",
      "headers": ["列名"],
      "units_row": ["单位"],
      "rows": [["单元格", "..."]],
      "notes": ["表注"],
      "locator": "table#table1.r3.c2"
    }
  ]
}
```

- 行列与单元格归属必须还原；合并单元格在 `notes` 注明跨度，不得把表头误当数据行。

## 3. 证据 locator 与 quote

| 载体 | locator 格式 | quote 内容 |
|---|---|---|
| 图片 | `img#fig.png.subb.axis.y@px,py` | 轴标签/刻度/图例/图注逐字文本 |
| 数据点 | `img#fig.png.subb.s2.dp7@px,py` | 该点对应系列与刻度读数依据 |
| 表格 | `table#table1.r3.c2` | 单元格逐字原文 |
| PDF 文本 | `p3.col2.b12` | 段落/块逐字原文 |

- quote 必须是材料中的逐字片段，不改写、不补齐；OCR/渲染来源标 `type: ocr|render|pdftext`。
- 冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 状态与不确定性

- `status`：`ok | partial | insufficient_evidence | input_error`，诚实标注。
- 字段状态四态：`reported` / `not_reported` / `source_conflict` / `extraction_failed`。
- `uncertainty.not_reported`：题目要求但材料未报告的内容。
- `uncertainty.conflicts`：同一指标多来源不一致，逐项带两个来源。
- `uncertainty.low_confidence`：模糊、过曝、重叠、残差大等导致的低置信读数。

## 5. 标定与误差口径

- 线性轴 `value = slope*pixel + intercept`；对数轴 `value = 10^(slope*pixel + intercept)`。
- 2 个刻度锚点为精确解；≥3 个为最小二乘，`max_abs_rel_err > 5%` 时该系列标 `low_confidence` 并附残差，不当精确值。
- 有效数字按原图刻度间隔决定；单位、量级原样保留，不把 mV 当 V、不把对数轴当线性轴。

## 6. 降级代码（写入 `limitations`）

| 代码 | 含义 |
|---|---|
| `no_pixels` | 未提供该图原始像素 |
| `no_ticks` | 无可见刻度，无法标定 |
| `cropped` | 图被裁剪，刻度/图例不完整 |
| `legend_missing` | 图例缺失，系列归属无法确定 |
| `unit_unknown` | 单位未标注 |
| `overexposed` | 过曝导致部分元素不可读 |
| `overlap` | 曲线重叠，个别点无法分离 |
| `scanned` / `garbled_font` | 扫描件 / 乱码字体 |
| `missing_software` | OCR/渲染等软件不可用 |

任何一项命中即标 `partial` 或 `insufficient_evidence`，并把对应元素置为 `undetermined`，不猜测补齐。

## 7. 校验规则（`scripts/selftest.py` 依据）

1. `result.json` 为合法 JSON 对象，含 `case_id`（字符串）与合法 `status`。
2. `sources`、`pending_human`、`change_log` 为数组；`uncertainty` 含三个数组。
3. 每个 `sources` 项含非空 `locator` 与 `quote`。
4. `figure` 中每个 `data_point` 与关键结论均带 `locator`。
5. 空目录、坏 JSON、缺输入三种情况均退出码 0 且产出合法结果。
