# 图面语法：样本计数柱状图与误差线

本文件定义 `figure_model.json` 的图面语义与渲染规则，是「改数据重绘」的语法依据。
渲染器只读 `figure_model.json`，不读原始材料；任何图面改动都落到 model 后重跑 render。

## 1. 中间表示（三段式）

- `measurements.json`：逐行原文台账。每条含 `group/value/error/error_lo/error_hi/
  n/unit/error_type/source_id/locator/quote/kind`。`kind=raw` 表示长格式原始重复测量，
  `kind=summary` 表示材料直接给出的汇总值。
- `figure_model.json`：渲染唯一事实来源（见 §2）。由台账计算或由 Agent 修正后写入。
- `figure.svg`：渲染产物，图元带 `data-evidence-id` / `data-source-ref` 可机器复核。

## 2. figure_model.json 字段

```json
{
  "schema_version": "1.0",
  "case_id": "unknown",
  "title": "图标题",
  "kind": "bar",
  "axes": {
    "x": {"label": "分组", "categories": ["A", "B"]},
    "y": {"label": "测量值", "unit": "", "min": null, "max": null}
  },
  "series": [
    {"id": "s1", "label": null, "color": "#1f77b4",
     "data": [{"category": "A", "value": 12.5, "n": 6,
               "error": 1.8, "error_lo": null, "error_hi": null,
               "error_type": "sd", "unit": "",
               "source_id": "S1", "locator": {"file": "data.csv", "row": 2},
               "quote": "逐字原文"}]}
  ],
  "legend": [], "show_values": true, "show_n": true, "show_error": true,
  "source_ref": "data.csv"
}
```

## 3. 坐标系统

- 柱状图 y 轴默认从零开始；数据含负值时放开下界。y 上界取「value + error_hi」包络并留 15% 头空间。
- `axes.x.categories` 为有序组别列表，按此顺序等距排布柱；`category` 必须属于该列表。
- 多序列：同类内分组并排，图例由 `legend` 数组驱动，与 series 同源。

## 4. 误差语义（硬约束）

- 三种误差不可混用：`sd`（样本离散）、`sem`（SD/√n，均值推断）、`ci`/`ci95`
  （置信区间）。**判定唯一依据是来源列名/原文，不根据数值大小反推。**
- 对称误差：`error` 为半宽，误差线为 `value ± error`。
- 非对称误差：`error_lo`/`error_hi` 为上下半宽，`value - error_lo` 到 `value + error_hi`；上下界不倒置。
- 误差类型未标明 → `error_type=unspecified`，写 uncertainty 提示人工确认，不默认当作 SEM。
- 无误差列 → `show_error=false`，不画误差线；`n=1` 时不画推断性误差线。

## 5. 统计量（纯标准库）

长格式原始重复测量按组计算：`n = len(values)`；`mean = Σx/n`；
`SD = sqrt(Σ(x-mean)²/(n-1))`（n≥2）；`SEM = SD/√n`；
`95%CI 半宽 = t_{0.975,n-1} · SEM`。t 分位数由不完全贝塔函数（连分式）+ 二分法求得。

## 6. 标注与图例

- `show_n`：有 n 列时在误差线上方标 `n=X`（斜体）；n 缺失不标注。
- `show_values`：柱上方标数值（≤24 根柱时默认开启）。
- `show_error`：有误差数据时画竖线与上下横帽（帽宽 = 柱宽 × 0.28）。
- 图例仅多序列时出现；单序列不画冗余图例。

## 7. 分层与导出

SVG 语义分层：`background/grid/axes/bars/errorbars/annotations/xlabels/axistitles/
legend/title`。导出只做栅格化/矢量化转换，不改变图面语义。PNG 优先外部渲染器
（rsvg-convert/inkscape/magick/cairosvg/chromium），缺失用内置 zlib 光栅化兜底；
PDF 始终用内置 base-14 矢量写器，非 Latin-1 文本以 '?' 替换并写 uncertainty，
可编辑源 SVG 为权威文本载体。
