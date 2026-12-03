# figure_model.json：图表结构化中间表示规范

`schema: sci-figure-model/1.0`。这是本 Skill 区别于“直接写答案”的核心：先把一张图拆成**可复核的元素模型**，再按契约把结论回填 result.json。每个元素都带证据三元组 `locator` / `quote` / `confidence`。

## 1. 定位约定（locator）

| 前缀 | 含义 | 示例 |
|---|---|---|
| `fig<N>` | 第 N 张图 | `fig1` |
| `.panel<label>` | 子图 | `fig1.panelA` |
| `.axis:x\|y1\|y2` | 轴 | `fig1.panelA.axis:x` |
| `.tick:<label>` | 刻度 | `fig1.panelA.axis:y1.tick:0.5` |
| `.series:<name>` | 系列 | `fig1.panelA.series:Control` |
| `.point:<i>` | 数据点 | `fig1.panelA.series:Control.point:3` |
| `.peak:<i>` | 光谱峰 | `fig1.panelA.series:IR.peak:2` |
| `.errorbar:<i>` | 误差线 | `fig1.panelA.series:A.errorbar:0` |
| `.sig:<i>` | 显著性标记 | `fig1.panelA.sig:0` |
| `.scalebar` | 比例尺 | `fig2.scalebar` |
| `.caption` | 图注 | `fig1.caption` |
| `.px:<x>,<y>` | 像素锚点（图像坐标，y 向下） | `fig1.panelA.px:412,388` |

`quote` 取值规则：文本类元素用 OCR/图注**逐字原文**；像素几何类元素用结构化字符串 `类型 at px(x,y), 读数`（如 `peak at px(412,388), y≈0.62`）。`confidence` 取 `high|medium|low`，与 uncertainty 三数组联动。

## 2. 顶层结构

```json
{
  "schema": "sci-figure-model/1.0",
  "figure_id": "fig1",
  "source": {"path": "figure.png", "kind": "image",
             "width_px": 1200, "height_px": 900, "render_note": null},
  "panels": [ { ... } ],
  "evidence": { "<数值路径>": {"locator": "...", "quote": "...", "type": "ocr|visual|caption"} }
}
```

`source.render_note` 记录图像来源（直接图片 / PDF 渲染页 / OCR），便于复核者判断读数可信度。

## 3. 轴模型（panel.axes[]）

```json
{
  "axis": "y1",
  "type": "linear",              // linear | log
  "orientation": "left",          // bottom | left | right | top
  "label_ocr": "Fluorescence (a.u.)",
  "unit": "a.u.",
  "unit_ocr": "(a.u.)",
  "tick_range": [0, 1],
  "ticks": [{"label": "0", "value": 0, "pixel": [120, 800], "source": "ocr"}],
  "calibration": {"kind": "leastsq", "m": 0.001, "c": -0.1,
                  "residual_max": 0.0, "residual_rms": 0.0}
}
```

- 标定由 `scripts/calibrate.py` 计算后回填；`m`/`c` 满足 `data = m*coord + c`（线性）或 `data = 10**(m*coord+c)`（对数）。
- 坐标约定：x 轴 `coord = pixel_x`；y 轴 `coord = height - pixel_y`。
- 双轴：`y1`（左）与 `y2`（右）分别建 axis 条目，系列通过 `series.y_axis` 归属。

### 轴类型判别规则（读得准的判据）

- 线性轴：等量数据步进对应等像素间距；任取两刻度校验 `(coord2 - coord1) / (data2 - data1)` 近似常数。
- 对数轴：等倍数（decade）步进对应等像素间距；`1→10` 与 `10→100` 的像素距离相等，越接近 0 刻度越稀疏；所有锚点 `data > 0`。
- 双轴：左右/上下各有一组刻度时分别建 `y1`/`y2`（或 `x1`/`x2`），系列按图例或连线归属到对应轴，禁止跨轴混读。
- 单位量级：以刻度/轴标签的 OCR 原文为准；`m`/`µ`/`n` 前缀与上标数字逐字保留，不自行缩放；读不出标 `unit_unknown` 而非猜一个量级。

## 4. 系列模型（panel.series[]）

```json
{
  "name": "Control",
  "legend_ocr": "Control",
  "style": "solid line + filled circles",
  "y_axis": "y1",
  "points": [
    {"index": 0, "pixel": [120, 760], "data": {"x": 0, "y1": 0.02},
     "certainty": "read", "locator": "fig1.panelA.series:Control.point:0"}
  ],
  "trend": "单调上升后平台",
  "trend_evidence": "direct",
  "errorbars": [
    {"at": {"x": 1.0, "y1": 0.2}, "type": "sd", "magnitude": 0.03, "unit": "a.u.",
     "locator": "fig1.panelA.series:Control.errorbar:0"}
  ]
}
```

- `certainty` 区分 `read`（像素直接读）与 `inferred`（插值/外推/目测），后者必须写推断依据。
- `trend_evidence` 三态：`direct` / `inferred` / `unknown`，与讲得清口径一致。
- 数据点数字化后另存 CSV（`/app/output/fig<N>.csv`），列头为 `index,x,y,unit,error_type,error`。

## 5. 注释模型（panel.annotations）

```json
{
  "significance": [
    {"pair": ["A", "B"], "marker": "**", "p_value": "p<0.01",
     "pixel": [340, 210], "locator": "fig1.panelA.sig:0"}
  ],
  "scalebar": {"length_um": 10, "pixel_length": 200, "unit": "µm",
               "label_ocr": "10 µm", "locator": "fig2.scalebar"}
}
```

- 显著性标记必须写“哪两组比较”；`ns` 与具体 p 值标记都如实记录，不自行换算显著性。
- 比例尺换算：实际尺寸 = `length_um / pixel_length * 目标像素长度`，换算式写进 evidence。

## 6. 图注与子图编号（panel.caption / panel.label）

```json
{
  "panel_id": "A",
  "label_ocr": "a",
  "caption": "Figure 1. (a) ... (b) ...",
  "caption_locator": "fig1.caption",
  "confidence": "high"
}
```

多子图综合结论只在 `report.md` 中给出，且每个跨子图陈述都标注它引用了哪些 panel 的哪些元素（locator 列表），禁止不标明来源的跨子图配号。

## 7. 缺口与冲突

- 题面/图注提到但未给像素的图表 → `mentioned_but_absent`（plan.json）+ `uncertainty.not_reported`，不建 panel。
- 同一数值两处读数不一致 → 两处都进 `sources` 且标 `source_conflict`，result.json 顶层数值字段保留两值并说明。
- 读不出的元素 → `confidence=low` + `extraction_failed` 状态，进 `pending_human`，不猜测补齐。
