# 图表语法与统计量规范（figure-grammar）

## 1. 支持的图类型

`figure_spec.json` 的 `chart.type` 取以下值，均带误差线：

| type | 语义 | 适用 |
|-|-|-|
| `bar` | 柱状图 + 误差线 | 只有 mean ± error，无个体值 |
| `bar_dot` | 柱状图 + 个体值散点 + 误差线 | 有原始个体值，n 较小（推荐） |
| `dot` | 个体值散点 + 均值线 + 误差线 | 强调样本计数，n ≤ 30 |

选择规则：有 `values` 个体值则默认 `bar_dot`，否则 `bar`；`case.json` 的
`chart_type` 提示可覆盖（bar / dot / box 三者归一化）。

## 2. 统计量与误差线语义

对 n 个观测值 `x_i`：

- 均值：`mean = Σx_i / n`
- 样本标准差：`sd = sqrt(Σ(x_i-mean)²/(n-1))`，n=1 时为 0
- 标准误：`sem = sd / sqrt(n)`
- 95% 置信区间半宽：`ci = t_{0.975, n-1} · sem`（df≥30 取 1.96）

误差线类型判定优先级（**显式列 > case 提示 > 计算默认**）：

1. 表头显式 `sd`/`std` 列 → SD；`sem`/`se` 列 → SEM；`ci` 列 → 95% CI；
2. `mean ± err` 单元格拆分 → 按相邻上下文默认 SD；
3. 原始个体值列（rep1/rep2/...）→ 计算 SD（同时给出 n、mean）；
4. 只给 mean 与 n、无误差 → 不脑补，标 `not_reported`。

图例必须写清误差线类型：`Error bar: mean ± SD` / `± SEM` / `± 95% CI`。

## 3. figure_spec.json 结构

```json
{
  "schema": "bio-count-plot/1.0",
  "title": "图标题",
  "chart": {"type": "bar_dot", "error_bar": "SD",
            "show_counts": true, "show_individual": true},
  "x": {"label": "Group", "groups": [
    {"id": "g1", "label": "Control", "n": 12, "mean": 1.05,
     "error": 0.21, "error_type": "SD", "unit": "", "values": [1.0, 1.1],
     "color": "#4C72B0", "source_ref": "data.csv",
     "locator": {"table": "data.csv", "row": 0},
     "quote": "Control, 12, 1.05, 0.21"}]},
  "y": {"label": "Value", "unit": "", "min": 0, "max": 3.72},
  "canvas": {"width": 1600, "height": 1000},
  "colors": ["#4C72B0", "#DD8452", ...],
  "evidence_map": ["ev_001"]
}
```

同一份 spec 同时驱动 SVG 渲染器与纯 Python PNG 兜底渲染器，保证「改数据
重跑 render 即重绘、两格式同源」。

## 4. SVG 分层约定

主产物 `figure.svg` 为可编辑分层 SVG，按图层组织：

- `layer-background` / `layer-grid`（网格与 y 刻度）
- `layer-axes`（轴线、刻度线、y 轴数字）
- `layer-plot`（柱、散点、均值线）
- `layer-errorbars`（误差线与 cap）
- `layer-labels`（x 轴标签、n 标注、y 轴标题）
- `layer-legend`（误差线类型与 n 说明）
- `layer-title`（图标题）

所有柱/点写 `data-group`、`data-role`（bar/dot/errorbar）、`data-evidence-id`，
文本为可编辑 `<text>` 元素，改标签无需整张重画。

## 5. 布局与配色

- 画布 1600×1000，左边距 130、右边距 60、上边距 110、下边距 150（像素）。
- y 轴刻度用「nice ticks」：1/2/5×10^k 步长，最多 6 格；柱状图基线为 0。
- x 轴分组居中，柱宽 ≤ 110px；误差线 cap 半宽 12px。
- 色板为色盲友好的 Okabe-Ito 派生前 15 色，循环使用。
- 散点抖动为确定性伪随机 `((g*7+j*13)%11-5)/5`，保证重复运行结果一致。

## 6. 长表 / 宽表解析

- **长表**：一个分组列 + 一个数值列且分组重复 → 按组聚合个体值。
- **宽表**：分组列 + n/mean/sd/sem/ci 列，或分组列 + 多个个体值列（rep*）。
- **内嵌 JSON**：`case.json` 的 `data`/`table`/`values`；`{group:[...]}`
  映射视为长表；记录列表按字段并集转宽表。
- 数值解析支持千分位逗号、科学计数法、`mean ± err` 拆分、BOM/坏编码容错。
