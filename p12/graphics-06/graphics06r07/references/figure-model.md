# figure_model.json 图形模型规范（v1.0.0）

本文件定义核心中间产物 `figure_model.json` 的结构。渲染器 `core.render_svg` 是
`figure_model -> SVG` 的纯函数：同一模型重复渲染结果一致，改数据/改模型即可重绘，
模型本身可做 schema 校验、diff 与审计。

## 顶层

| 键 | 类型 | 必填 | 说明 |
|-|-|-|-|
| schema_version | string | 是 | 固定 `1.0.0` |
| case_id | string | 是 | 案例标识，缺失填 `unknown` |
| task_hint | string | 否 | 任务一句话摘要 |
| figure | object | 是 | 图形定义，见下 |
| provenance | array | 是 | series 与证据的映射 |
| evidence_map | array | 是 | 证据条目（locator + quote） |
| sources | array | 否 | 材料来源清单 |

## figure

| 键 | 说明 |
|-|-|
| title | 整图标题（可为 null） |
| size_cm | [宽, 高]，单位 cm，渲染时按 96dpi 换算 px |
| ncols / nrows | 面板网格（缺省 ncols=面板数，nrows=1） |
| style | 见下 |
| panels | 面板数组 |

`style`：`font_family`、`font_size`、`tick_font_size`、`colors`（色盲友好调色板）、
`grid`（bool）、`linewidth`。

## panel

| 键 | 说明 |
|-|-|
| id | 唯一标识，如 `panel_charge_discharge` |
| kind | `charge_discharge / cycling / rate / dqdv / xy_line` |
| title | 面板标题 |
| axes | 轴数组（`x`、`y`、可选 `y2` 右轴） |
| series | 序列数组 |
| legend | `{loc, items:[{label, series_id}]}`，items 必须与 series.label 同源 |
| annotations | 可选标注数组 |

轴字段：`id`、`label`、`unit`（null 表示无单位）、`scale`（`linear`，预留 `log`）、
`limits`（[min,max] 或 null；null 表示由数据范围自动计算并加 5% 边距）。

## series

| 键 | 说明 |
|-|-|
| id | 唯一标识 |
| label | 图例标签（legend.items 派生自它） |
| kind | `line / scatter` |
| x_axis / y_axis | 绑定到 `x`/`y`/`y2` |
| x / y | 显式数值数组（渲染器内嵌点数上限 2500，超限自动降采样） |
| color / linewidth / linestyle / marker | 可选覆盖样式；`linestyle` 支持 `solid`/`dashed` |
| evidence_id | 指向 evidence_map 条目（必填） |
| source_ref | 来源文件名（必填） |

充放电面板的 series 由容量拐点拆分：`charge`（实线）与 `discharge`（虚线）各为独立序列，
避免把充放电路径混画成一条单调线。

## 约束（validate 检查）

1. 每个 series 必须有 `evidence_id` 且指向存在的证据条目。
2. 每个 evidence 条目必须有 `locator` 与 `quote`。
3. `legend.items` 的 `series_id` 必须能在 `series` 中找到。
4. 双轴面板 `y` 与 `y2` 的量纲不得混用（容量/电压/效率分属不同轴）。

## 最小示例（非正式答案，仅说明结构）

```json
{
  "schema_version": "1.0.0",
  "case_id": "case-000",
  "figure": {
    "size_cm": [17, 6.2], "ncols": 2, "nrows": 1,
    "style": {"font_family": "Arial, sans-serif", "grid": true,
              "colors": ["#1f77b4", "#d62728", "#2ca02c"]},
    "panels": [{
      "id": "panel_cycling", "kind": "cycling", "title": "循环性能",
      "axes": [
        {"id": "x", "label": "Cycle Index", "unit": null, "scale": "linear"},
        {"id": "y", "label": "Specific Capacity", "unit": "mAh/g", "scale": "linear"},
        {"id": "y2", "label": "Coulombic Efficiency", "unit": "%", "scale": "linear"}
      ],
      "series": [
        {"id": "s_cap", "label": "Specific capacity", "kind": "line",
         "x_axis": "x", "y_axis": "y", "x": [1,2,3], "y": [150,148,145],
         "evidence_id": "ev_001", "source_ref": "data.csv"},
        {"id": "s_ce", "label": "Coulombic efficiency", "kind": "line",
         "x_axis": "x", "y_axis": "y2", "x": [1,2,3], "y": [98,98.5,98.2],
         "evidence_id": "ev_002", "source_ref": "data.csv"}
      ],
      "legend": {"loc": "best", "items": [
        {"label": "Specific capacity", "series_id": "s_cap"},
        {"label": "Coulombic efficiency", "series_id": "s_ce"}]},
      "annotations": []
    }]
  }
}
```
