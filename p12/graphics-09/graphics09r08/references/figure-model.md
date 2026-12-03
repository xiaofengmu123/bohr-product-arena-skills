# 两级中间表示规范（plan.json → figure_model.json）

本包的核心设计是**结构化中间产物驱动、可复核**：数字化与重绘不直接写 SVG，
而是先落两级 JSON 中间表示；渲染、数据导出、校验、scorecard 全部由中间表示派生，
因此每一步都能独立复核、改动数据后能确定性重绘。

## 1. plan.json（提取计划，第一级）

在正式逐点数字化**之前**写。作用是先声明「要从这张图提取什么」，把意图与执行分离，
防止拿到图就凭直觉画。字段与基础版一致，新增对双 y 轴的规划：

```json
{
  "schema_version": "1.1.0",
  "case_id": "challenge-...",
  "source_image": {"path": "figure.png", "width_px": 1200, "height_px": 900},
  "axes": {
    "x": {"label": "Time", "unit": "s", "scale": "linear",
          "min_hint": 0, "max_hint": 120, "tick_anchors_planned": [0, 30, 60, 90, 120]},
    "y": {"label": "Abs", "unit": "a.u.", "scale": "linear",
          "min_hint": 0, "max_hint": 1.0, "tick_anchors_planned": [0, 0.5, 1.0]},
    "y2": {"label": "Conc", "unit": "mM", "scale": "linear",
           "min_hint": 0, "max_hint": 10, "tick_anchors_planned": [0, 5, 10]}
  },
  "curves_planned": [
    {"id": "c1", "label": "WT", "color": "#1f77b4", "y_axis": "y", "evidence_id": "ev_curve_c1"},
    {"id": "c2", "label": "KO", "color": "#d62728", "y_axis": "y2", "evidence_id": "ev_curve_c2"}
  ],
  "legend_planned": [{"curve_id": "c1", "label": "WT"}, {"curve_id": "c2", "label": "KO"}],
  "annotations_planned": [],
  "uncertainty_planned": [],
  "status": "planned"
}
```

要点：

- `scale` 只允许 `linear` 或 `log`；log 轴的标定值必须 >0。
- `tick_anchors_planned` 是「计划读取哪些刻度做标定」，鼓励读取 ≥3 个刻度，
  便于检查轴是否线性（2 点只能插值，无法发现轴弯曲）。
- `axes.y2` 为 `null` 表示无右轴；有双纵轴时按每条曲线规划其 `y_axis`。
- 每条计划都应带 `evidence_id`，指向 evidence_map 中一条有 locator + 逐字 quote 的证据。

## 2. figure_model.json（结构图模型，第二级，渲染单一事实源）

由 plan.json 初始化（`main.py model --init`），再填入逐点数据。**渲染 SVG、写
CSV/JSON 数据、残差/覆盖复核、scorecard 求值都只读这一份模型。**

```json
{
  "schema_version": "1.1.0",
  "case_id": "challenge-...",
  "source_image": {"path": "figure.png", "width_px": 1200, "height_px": 900},
  "axes": {
    "x": {"label": "Time", "unit": "s", "scale": "linear", "min": 0, "max": 120,
          "calibration": [
            {"value": 0, "pixel": 140, "evidence_id": "ev_ax_x_0"},
            {"value": 120, "pixel": 1060, "evidence_id": "ev_ax_x_1"}
          ]},
    "y": {"label": "Abs", "unit": "a.u.", "scale": "linear", "min": 0, "max": 1.0,
          "calibration": [
            {"value": 0, "pixel": 820, "evidence_id": "ev_ax_y_0"},
            {"value": 1, "pixel": 120, "evidence_id": "ev_ax_y_1"}
          ]},
    "y2": {"label": "Conc", "unit": "mM", "scale": "linear", "min": 0, "max": 10,
           "calibration": [
             {"value": 0, "pixel": 820, "evidence_id": "ev_ax_y2_0"},
             {"value": 10, "pixel": 120, "evidence_id": "ev_ax_y2_1"}
           ]}
  },
  "curves": [
    {"id": "c1", "label": "WT", "color": "#1f77b4", "y_axis": "y",
     "marker": "none", "linestyle": "solid", "evidence_id": "ev_curve_c1",
     "points": [
       {"x": 0, "y": 0.02, "pixel_x": 140, "pixel_y": 812,
        "evidence_id": "ev_c1_001", "data_origin": "read"}
     ]},
    {"id": "c2", "label": "KO", "color": "#d62728", "y_axis": "y2",
     "marker": "circle", "linestyle": "dashed", "evidence_id": "ev_curve_c2",
     "points": []}
  ],
  "legend": [{"curve_id": "c1", "label": "WT", "evidence_id": "ev_legend_1"},
             {"curve_id": "c2", "label": "KO", "evidence_id": "ev_legend_2"}],
  "annotations": [],
  "title": "", "notes": ""
}
```

字段语义：

- `calibration`：轴刻度锚点 `(value, pixel)`，用于数据坐标 ↔ 像素坐标双向映射。
  每轴至少 2 个；不足时 validate 报硬错误。
- `curves[].y_axis`：`"y"` 或 `"y2"`，声明该曲线使用左轴或右轴；缺省 `"y"`。
- `curves[].points[]`：每个点同时存**数据坐标** `(x, y)` 与**像素锚点**
  `(pixel_x, pixel_y)`。`data_origin` 为 `read`（数据值与像素都独立读，可互相校验）
  或 `derived`（数据值由像素经标定算出）。
- `color`/`marker`/`linestyle`：控制图例与曲线绘制；图例项与曲线同源引用 `curve_id`。
- `source_image.width_px/height_px`：渲染 SVG 画布与源图等尺寸，便于叠加目视比对。

## 3. 数据 ↔ 像素映射与三重复核

标定后由 `axis_forward`（数据→像素）与 `axis_inverse`（像素→数据）做线性/log 插值。
本版在残差复核之上增加两项复核：

1. **残差复核** `compute_residuals`：把每个点的 `(x, y)` 经标定重投影回像素，与记录的
   `pixel_x/pixel_y` 比较。残差 >6px 说明数据值与像素锚点互相矛盾，或标定不足以表达
   轴非线性；validate 记 warning。
2. **覆盖复核** `compute_coverage`：逐点检查数据坐标是否落在标定范围
   `[min, max]` 内；越界通常是「读错一个数量级/标错刻度」的强信号。
3. **单调性复核**：对常规 x 序曲线检查 x 是否单调递增；非单调仅记 warning
   （回环/参数曲线可能合法）。

## 4. 溯源约定

- 每个关键结论/数值/图元都带 `evidence_id`，指回 `evidence_map` 中的一条记录；该记录
  必须含 `locator`（结构化定位：页码/像素区域/文件行）与 `quote`（材料逐字原文；图像
  数字化时填「在像素 (x,y) 处读得值 v」等可复核描述）。缺任一者 validate 报错。
- 渲染器把 `evidence_id` 写成 SVG 元素的 `data-evidence-id`，像素锚点写成
  `data-pixel-x/y`，实现「图元 ↔ 证据」机器可复核互指。
- `status` 五态：`confirmed` / `inferred` / `pending_human` / `conflict` /
  `not_reported`。
- merge 会交叉检查图模型引用的 evidence_id 是否都有证据记录，悬挂引用记 warning。

## 5. 关键约束

- 严禁凭文件名或领域标签脑补基因名、浓度、时间点、单位；所有数值必须来自图像逐点读数
  或材料逐字片段。
- 不确定的曲线/点标 `data_origin="derived"` 并在 uncertainty 说明，或标
  `pending_human`；绝不编造。
- 材料是 PDF 时，先 `pdftoppm` 栅格化再数字化，并在 sources 标注「PDF 栅格化，需人工
  复核」。
