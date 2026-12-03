# dataset.json 与 plot_spec.json 规范（v1.0.0）

本 Skill 的中间表示拆成**数据层**与**视图层**，二者解耦：

- `dataset.json`：忠实保留材料中的列名、单位、角色与列式数值，不含绘图样式。
- `plot_spec.json`：只按**列名 + 过滤器**引用数据，不内嵌坐标数组；渲染时由
  `render` 把列引用解析为坐标，故同 schema 的不同数据可直接复用同一 spec。

## 1. dataset.json（数据层）

| 键 | 类型 | 必填 | 说明 |
|-|-|-|-|
| schema_version | string | 是 | 固定 `1.0.0` |
| case_id | string | 是 | 案例标识，缺失填 `unknown` |
| source_ref | string | 是 | 来源文件名（相对名） |
| source_path | string | 是 | 材料绝对路径 |
| kind | string | 是 | `tabular` / `text` / `image` / `pdf` / `unknown` |
| table | object | 是 | 表头、列元数据与列式数值 |
| parse | object | 是 | delimiter、has_header、encoding、bytes、truncated、note |

`table` 结构：

| 键 | 说明 |
|-|-|
| columns | 数组；每项 `{name, role, unit, dtype, non_missing, sample}` |
| n_rows | 数据行数 |
| values | 列式数组：`{列名: [数值或字符串]}`，数值统一 float、缺值 null |

列 `role` 取值：`cycle / voltage / capacity / charge_capacity / discharge_capacity /
efficiency / branch / sample / current / time / rate / other`。`unit` 由表头启发式推断
（`V`、`mAh/g`、`mAh`、`Ah`、`%`、`mA`、`h`、`C` 等），推断不出为 `null`；不得虚构单位。

## 2. plot_spec.json（视图层）

顶层：`schema_version`、`case_id`、`datasets`（dataset.json 路径列表）、`figure`、
`provenance`、`evidence_map`、`sources`、`decisions`。

`figure`：

| 键 | 说明 |
|-|-|
| title | 整图标题（可为 null） |
| size_cm | [宽, 高]，渲染按 96dpi 换算 px |
| ncols / nrows | 面板网格 |
| style | `font_family / font_size / tick_font_size / colors / grid / linewidth` |
| panels | 面板数组 |

`panel`：

| 键 | 说明 |
|-|-|
| id | 唯一标识，如 `panel_gcd` |
| kind | `charge_discharge / cycling / rate / xy_line` |
| title | 面板标题 |
| axes | 轴数组；每项 `{id, column, label, unit, scale, limits}` |
| series | 序列数组 |
| legend | `{loc, items:[{label, series_id}]}`，items 与 series.label 同源 |
| annotations | 可选标注 |

`series`（关键：只引用列，不内嵌坐标）：

| 键 | 说明 |
|-|-|
| id | 唯一标识 |
| label | 图例标签（legend.items 派生自它） |
| kind | `line / scatter` |
| column_x / column_y | 引用 dataset 的列名（必填） |
| x_axis / y_axis | 绑定 `x` / `y` / `y2` |
| filters | 可选；`[{column, op, value}]`，op ∈ `== / != / in / < / <= / > / >=` |
| color / linewidth / linestyle / marker / markersize | 可选样式覆盖 |
| evidence_id | 指向 evidence_map 条目（必填） |
| source_ref | 来源文件名（必填） |

充放电面板常用 `filters`：`{column:"Cycle", op:"==", value:1}` 与
`{column:"Branch", op:"==", value:"charge"}`（或 `discharge`）以拆分充放分支；多样品用
`{column:"Sample", op:"==", value:"A"}`。

## 3. 渲染前 check 的校验项

1. 每个 `series.column_x/column_y` 引用的列存在于对应 dataset。
2. 每个 `filters[].column` 引用的列存在；过滤后点数 > 0。
3. 每个 panel 的 `axes[].column` 存在；`y` 与 `y2` 若同时存在，两者绑定的系列分属不同
   量纲（容量/效率/电压不得混轴）。
4. `legend.items[].series_id` 必须能在 `series` 中找到；label 与 series.label 一致。
5. 每个 series 有 `evidence_id` 且指向存在的 evidence 条目；evidence 每条有
   `locator` + `quote`。

## 4. 渲染语义（确定性）

`render` 是 `(plot_spec, dataset) -> SVG` 的纯函数：按 series 的 filters 过滤 dataset 行，
按 column_x/column_y 取列 → 数值坐标，再走线性轴映射与路径/散点绘制。轴范围由数据计算并
加 5% 边距，或尊重显式 `limits`。同一输入重复渲染结果逐字节一致（无随机、固定调色板）。

## 5. 最小示例（结构说明，非正式答案）

```json
{
  "schema_version": "1.0.0",
  "case_id": "case-000",
  "datasets": ["/app/work/dataset.json"],
  "figure": {
    "size_cm": [16, 5], "ncols": 1, "nrows": 1,
    "style": {"font_family": "Arial, Helvetica, sans-serif", "grid": true,
              "colors": ["#1f77b4", "#d62728", "#2ca02c"]},
    "panels": [{
      "id": "panel_cyc", "kind": "cycling", "title": "循环性能",
      "axes": [
        {"id": "x", "column": "Cycle", "label": "Cycle number", "unit": null, "scale": "linear"},
        {"id": "y", "column": "Discharge capacity", "label": "Specific capacity", "unit": "mAh/g", "scale": "linear"},
        {"id": "y2", "column": "Coulombic efficiency", "label": "Coulombic efficiency", "unit": "%", "scale": "linear"}
      ],
      "series": [
        {"id": "s_cap", "label": "Specific capacity", "kind": "line",
         "column_x": "Cycle", "column_y": "Discharge capacity", "x_axis": "x", "y_axis": "y",
         "filters": [], "evidence_id": "ev_001", "source_ref": "data.csv"},
        {"id": "s_ce", "label": "Coulombic efficiency", "kind": "line",
         "column_x": "Cycle", "column_y": "Coulombic efficiency", "x_axis": "x", "y_axis": "y2",
         "filters": [], "evidence_id": "ev_002", "source_ref": "data.csv"}
      ],
      "legend": {"loc": "best", "items": [
        {"label": "Specific capacity", "series_id": "s_cap"},
        {"label": "Coulombic efficiency", "series_id": "s_ce"}]},
      "annotations": []
    }]
  }
}
```
