# 曲线图面语法与数据结构（curve-grammar）

本文件规定 `figure_spec.json`、`recovered_data.json`、`evidence_map.json` 的字段语义，
是 render/export/validate 与证据溯源共用的单一事实来源。

## 1. figure_spec.json（Agent 读图后填写，驱动追踪与重绘）

```json
{
  "case_id": "challenge-c429b75d",
  "source": "figure.png",
  "plot_box": [60, 40, 360, 260],
  "color_tolerance": 110,
  "grid": true,
  "title": "",
  "axes": {
    "x": {"min": 0, "max": 10, "scale": "linear", "label": "Time", "unit": "s"},
    "y": {"min": 0, "max": 1, "scale": "linear", "label": "Value", "unit": ""}
  },
  "curves": [
    {"id": "c1", "color": [200, 40, 40], "label": "Control", "marker": "none",
     "evidence_id": "ev_003", "source_ref": "figure.png"}
  ],
  "legend": {"position": "upper_right"},
  "figure": {"width": 800, "height": 600},
  "margin": {"l": 80, "r": 30, "t": 44, "b": 62}
}
```

| 字段 | 语义 | 缺失时行为 |
|---|---|---|
| `plot_box` | 绘图区像素 `[x0,y0,x1,y1]`，左上到右下 | `ingest` 自动检测，仍失败则要求读图填写 |
| `axes.*.scale` | `linear` 或 `log` | 默认 `linear`；对数轴若 min/max≤0 自动回落线性并记 uncertainty |
| `axes.*.min/max` | 数据坐标范围（读图获得） | trace 直接报错，绝不猜值 |
| `axes.*.quote` | 逐字刻度文本（可选，如 `"0/2/4/6/8/10"`） | 缺省时 evidence quote 退化为「读图得到的刻度数值范围」 |
| `curves[].color` | 曲线 RGB，用于逐列像素归属 | 可参考 ingest_report 的 `auto_colors`，仍需读图确认 |
| `curves[].marker` | `none`/`circle`/`point` | 默认 `none` |
| `legend.position` | `upper_right`/`upper_left`/`lower_right`/`lower_left` | 默认 `upper_right` |

**像素坐标约定**：PNG 解码后左上角为 (0,0)，x 向右、y 向下；数据坐标 y 默认向上
增长（标定时按 `(y1 - py)/(y1 - y0)` 反转）。

## 2. recovered_data.json（trace 产出，数据单一事实来源）

```json
{
  "source": "figure.png",
  "note": "png",
  "plot_box": [60, 40, 360, 260],
  "axes": { "...": "与 spec 同构" },
  "curves": [
    {"id": "c1", "label": "Control", "color": [200, 40, 40],
     "path": "data_c1.csv", "n": 301,
     "x": [0.0, 0.02, "..."], "y": [0.5, 0.501, "..."]}
  ],
  "provenance": [
    {"element": "c1", "kind": "curve", "evidence_id": "ev_003",
     "source_ref": "figure.png", "mapping": "pixel->data", "version": "v1",
     "confirmed": true}
  ]
}
```

- 每条曲线同时写 `/app/output/data_<id>.csv`（表头 `x,y`），`recovered_data.json` 内联
  同一份数组以便单文件可复核；改任一处后重跑 render/export 即重绘。
- `n` 为像素列数；`x/y` 为标定后的数据坐标，不含平滑或外推。

## 3. evidence_map.json（溯源，本包强化点）

```json
{
  "id": "ev_003",
  "claim_kind": "curve_trace",
  "claim": "曲线 c1（Control）由 301 个像素列恢复为数据点",
  "source_ref": "figure.png",
  "locator": {
    "image": "figure.png", "kind": "curve", "axis": null,
    "region": {"x0": 60, "y0": 40, "x1": 360, "y1": 260},
    "color": [200, 40, 40]
  },
  "quote": "逐列取颜色 #c82828 像素的中位 y（5 点中值平滑）",
  "status": "inferred",
  "basis": "pixel",
  "maps_to": ["c1"],
  "notes": "抗锯齿/图例遮挡可致 ±1–2 px 偏差"
}
```

`claim_kind` 允许值：`axis_calibration`、`curve_trace`、`legend_text`、
`color_sample`、`unit_reading`、`marker_style`。

`status` 五态：`confirmed`（quote 支持 claim）、`inferred`（notes 写推理）、
`pending_human`、`conflict`、`not_reported`。

`basis` 允许值：`vision`（Agent 读图）、`pixel`（脚本像素计算）、`ocr`（OCR 识别）、
`text`（材料文本）。`quote` 对文本证据必须是逐字原文；对像素证据写精确可复现的操作式。

## 4. 渲染图面（render 的统一输出语法）

render 把 spec + recovered_data 映射为三层可编辑结构：

- `<g id="plot-box">`：轴框；`<g id="grid">`：浅灰网格；`<g id="ticks">` 与
  `<g id="tick-labels">`：刻度与标签（刻度值由 `nice_ticks` 从 min/max 生成）。
- `<g id="curves">`：每条曲线一个 `<path>`，携带 `data-evidence-id` 与
  `data-source-ref`，stroke 色取自 recovered_data 的 `color`（图例与曲线同源）。
- `<g id="legend">`：图例条目与曲线 label/color 逐项一致。

PNG/PDF 使用同一 Layout（margin/映射/刻度）栅格化或矢量化，保证三份产物几何一致。
