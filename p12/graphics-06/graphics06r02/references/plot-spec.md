# PlotSpec 契约与电池图族规范

本文定义 `plot_spec.json`（渲染的单一事实来源）的字段语义，以及三种电池图族
的科学约定。`scripts/main.py render` 只认这份 spec；改数据、改标签、改配色都
通过改 spec 后重跑 render 完成，不改渲染代码。

## 1. PlotSpec 顶层字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `case_id` | string | 是 | 案例标识，来自 `/input/case.json`，缺失填 `unknown` |
| `plot_type` | string | 是 | `charge_discharge` / `cycle_performance` / `rate_capability` |
| `title` | string | 否 | 图标题，可空 |
| `fig_size` | object | 否 | `{width, height}` 像素，默认 900×560 |
| `axes` | object | 是 | 见下 |
| `series` | list | 是 | 每条曲线/散点序列 |
| `legend` | object | 否 | `{show, position}`，position 取 `upper-right` 等 |
| `source_file` | string | 否 | 主数据文件名（溯源） |
| `data_preview` | object | 否 | 抽取阶段写入的数据预览，渲染不使用 |
| `notes` | list | 否 | 给 agent/复核者的提示 |

`axes` 结构：

```json
{
  "x":       {"label": "Cycle number", "unit": "", "scale": "linear"},
  "y_left":  {"label": "Specific capacity", "unit": "mAh g⁻¹", "scale": "linear"},
  "y_right": {"label": "Coulombic efficiency", "unit": "%", "scale": "linear"}
}
```

- `unit` 是纯显示文本，不参与数值换算；存储数值按原始单位，不乘 100 / 除 100。
- CE 若源表为 fraction（0.98）则 `y_right.unit` 不写 `%`；若为 percent（98）才写 `%`。
- `y_right.label` 为空表示单 Y 轴图。

## 2. series 字段

| 字段 | 说明 |
|---|---|
| `id` | 唯一标识，渲染为 `g#series-<id>` |
| `label` | 图例文本，与科学含义一致 |
| `axis` | `left` 或 `right`（双 Y 轴时 CE 用 right） |
| `x` / `y` | 等长数值数组；长度必须一致，否则 render 按最短对齐并告警 |
| `marker` | `o` `s` `^` `v` `d` `x` `+` `none` |
| `line` | `solid` `dashed` `dotted` `dashdot` `none` |
| `color` | `#rrggbb`；为空按内置色板循环 |
| `source` | `{file, columns:{x,y}, role}`，溯源用，渲染写进 `data-source-ref` |
| `evidence_id` | 可选；缺省按序列顺序自动生成 `ev_%03d` |
| `auto` | 布尔；`true` 表示由 extract 自动生成，未人工确认 |

图例由 `series` 列表驱动：增删序列即增删图例项，不另写图例定义（数据表驱动图例）。

## 3. 电池图族约定

### 3.1 charge_discharge（充放电曲线）

- X = 比容量（`mAh g⁻¹`）或容量（`mAh`）；Y = 电压（`V`）。
- 一圈充电 + 一圈放电构成两条轨迹；按圈次拆分时，每个 `series` 是一条轨迹，
  图例标注「Cycle 1 charge」「Cycle 1 discharge」等，不可把充放混为一条。
- 轨迹点按原始采集顺序连线，不做单调排序；若数据点稀疏，marker 用 `o` 保留点位。
- 电压窗口（如 2.5–4.2 V）若材料未给出，不臆测，写进 `uncertainty`。

### 3.2 cycle_performance（循环性能，最常用）

- X = 圈次（Cycle）；左 Y = 放电比容量（`mAh g⁻¹`）；右 Y = 库仑效率（`%`）。
- 容量与 CE 是两个不同科学量，分列两个 series、挂不同轴，不可把保持率当 CE 写入。
- 若只有容量无 CE，则只画左轴，`y_right.label` 置空。
- 每 Cycle 只能一条记录；重复记录不平均、不任选，须写 `uncertainty` 说明。

### 3.3 rate_capability（倍率性能）

- X = 圈次；Y = 比容量；按 C-rate 分组（`0.1 C`、`1C`、`C/10`），图例标各倍率。
- Rate 必须是显式文本；无单位数字或 `slow/fast` 之类的模糊值拒绝直接作图。

## 4. 溯源与可编辑性

- render 给每个 `series` 的 `<g>` 写 `data-evidence-id` 与 `data-source-ref`，
  与 `result.json` 的 `evidence_map[].maps_to` 通过 `series-<id>` 互指。
- 所有文本用 `<text>` 元素（可编辑），图元分层为 `<g id="grid|axes|ticks|series-*|legend">`。
- 改数据 → 改 `series[].x/y` 后重跑 render；改标签 → 改 `axes`/`series[].label` 后重跑；
  改配色 → 改 `series[].color` 或 spec 顶层 `colors` 数组。
