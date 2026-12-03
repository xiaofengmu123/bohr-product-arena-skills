# 两级中间表示规范（plan.json → figure_model.json）

本包的核心设计是**结构化中间产物驱动、可复核**：数字化与重绘不直接写 SVG，
而是先落两级 JSON 中间表示；渲染、数据导出、校验全部由中间表示派生，
因此每一步都能独立复核、改动数据后能确定性重绘。

## 1. plan.json（提取计划，第一级）

在正式逐点数字化**之前**写。作用是先声明「要从这张图提取什么」，把意图与
执行分离，防止拿到图就凭直觉画。

```json
{
  "schema_version": "1.0.0",
  "case_id": "challenge-...",
  "source_image": {"path": "figure.png", "width_px": 1200, "height_px": 900},
  "axes": {
    "x": {"label": "Time", "unit": "s", "scale": "linear",
          "min_hint": 0, "max_hint": 120, "tick_anchors_planned": [0, 30, 60, 90, 120]},
    "y": {"label": "Abs", "unit": "a.u.", "scale": "linear",
          "min_hint": 0, "max_hint": 1.0, "tick_anchors_planned": [0, 0.25, 0.5, 0.75, 1.0]}
  },
  "curves_planned": [
    {"id": "c1", "label": "WT", "color": "#1f77b4", "evidence_id": "ev_curve_c1",
     "note": "上曲线，从左上到右下"}
  ],
  "legend_planned": [{"curve_id": "c1", "label": "WT", "evidence_id": "ev_legend_1"}],
  "annotations_planned": [],
  "uncertainty_planned": [],
  "status": "planned"
}
```

要点：

- `scale` 只允许 `linear` 或 `log`；log 轴的标定值必须 >0。
- `tick_anchors_planned` 是「计划读取哪些刻度做标定」，鼓励读取 ≥3 个刻度，
  便于后续检查轴是否线性（2 点只能插值，无法发现轴弯曲）。
- 每条计划都应带 `evidence_id`，指向 evidence_map 中一条有 locator + 逐字 quote 的证据。

## 2. figure_model.json（结构图模型，第二级，渲染单一事实源）

由 plan.json 初始化（`main.py model --init`），再填入逐点数据。**渲染 SVG、
写 CSV/JSON 数据、残差复核都只读这一份模型。**

```json
{
  "schema_version": "1.0.0",
  "case_id": "challenge-...",
  "source_image": {"path": "figure.png", "width_px": 1200, "height_px": 900},
  "axes": {
    "x": {
      "label": "Time", "unit": "s", "scale": "linear", "min": 0, "max": 120,
      "calibration": [
        {"value": 0,   "pixel": 140,  "evidence_id": "ev_ax_x_0"},
        {"value": 120, "pixel": 1060, "evidence_id": "ev_ax_x_1"}
      ]
    },
    "y": {
      "label": "Abs", "unit": "a.u.", "scale": "linear", "min": 0, "max": 1.0,
      "calibration": [
        {"value": 0, "pixel": 820, "evidence_id": "ev_ax_y_0"},
        {"value": 1, "pixel": 120, "evidence_id": "ev_ax_y_1"}
      ]
    }
  },
  "curves": [
    {
      "id": "c1", "label": "WT", "color": "#1f77b4",
      "marker": "none", "linestyle": "solid",
      "evidence_id": "ev_curve_c1", "source_ref": "figure.png",
      "points": [
        {"x": 0, "y": 0.02, "pixel_x": 140, "pixel_y": 812,
         "evidence_id": "ev_c1_001", "data_origin": "read"}
      ]
    }
  ],
  "legend": [{"curve_id": "c1", "label": "WT", "evidence_id": "ev_legend_1"}],
  "annotations": [{"id": "a1", "x": 60, "y": 0.4, "text": "peak", "evidence_id": "ev_ann_1"}],
  "title": "", "notes": ""
}
```

字段语义：

- `calibration`：轴刻度锚点 `(value, pixel)`，用于数据坐标 ↔ 像素坐标双向映射。
  每轴至少 2 个；不足时 validate 报硬错误。
- `curves[].points[]`：每个点同时存**数据坐标** `(x, y)` 与**像素锚点**
  `(pixel_x, pixel_y)`。`data_origin` 为
  `read`（数据值与像素都独立读，可互相校验）或 `derived`（数据值由像素经标定算出）。
- `color`/`marker`/`linestyle`：控制图例与曲线的绘制；图例项与曲线同源引用
  `curve_id`，改颜色只改一处。
- `source_image.width_px/height_px`：渲染 SVG 画布与源图等尺寸，
  便于把重绘图叠加到原图上目视比对。

## 3. 数据 ↔ 像素映射与残差复核

标定后由 `axis_forward`（数据→像素）与 `axis_inverse`（像素→数据）做线性/log 插值。
`compute_residuals` 把每个点的 `(x, y)` 经标定重投影回像素，与记录的
`pixel_x/pixel_y` 比较：

- 残差 ≈ 0：数据值与像素锚点一致（`read` 点说明转写无误）。
- 残差 > 6px：说明数据值与像素锚点互相矛盾，或标定锚点不足以表达轴的非线性；
  validate 记为 warning，result.json 的 `digitization.axis_residuals` 给出
  rms / mean / max 及最大偏差点索引。

## 4. 溯源约定

- 每个关键结论/数值/图元都带 `evidence_id`，指回 `evidence_map` 中的一条记录；
  该记录必须含 `locator`（结构化定位：页码/像素区域/文件行）与 `quote`
  （材料逐字原文；图像数字化时 quote 填「在像素 (x,y) 处读得值 v」或「图中该处
  曲线通过」等可复核描述，缺一者 validate 报错）。
- 渲染器把 `evidence_id` 写成 SVG 元素的 `data-evidence-id`，像素锚点写成
  `data-pixel-x/y`，实现「图元 ↔ 证据」机器可复核互指。
- `status` 五态：`confirmed`（quote 支持）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致都记录）、
  `not_reported`（材料未记载，用于显式负向核验「无浓度/无时间点」）。

## 5. 关键约束

- 严禁凭文件名或领域标签脑补基因名、浓度、时间点、单位；所有数值必须来自图像
  逐点读数或材料逐字片段。
- 不确定的曲线/点标 `data_origin="derived"` 并在 uncertainty 说明，或标
  `pending_human`；绝不编造。
- 材料是 PDF 时，先 `pdftoppm` 栅格化再数字化，并在 sources 标注「PDF 栅格化，
  需人工复核」。
