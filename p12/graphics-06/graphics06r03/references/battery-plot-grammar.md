# 电池作图语法与列角色识别规范

本文件说明 `scripts/core.py` 如何把电池测试数据表映射为图元，供人工复核与二次
编辑。规则是纯函数：相同输入产生相同输出，无随机源。

## 1. 列角色识别

表头先做 `utf-8-sig` 读取，小写化并去除非字母数字后按关键词命中（优先级从高到低）：

| 角色 | 命中关键词 | 图法含义 |
|-|-|-|
| cycle | `cycle` / `循环` / `序号` | x 轴：循环数 |
| efficiency | `coulomb` / `efficiency` / `ce` / `库仑` / `效率` | 右 y 轴：库仑效率(%) |
| voltage | `voltage` / `potential` / `电压` / `电位` | y 轴：电压(V) |
| capacity | `capacity` / `容量` / `比容量` | y 或 x 轴：容量(mAh/g) |
| current | `current` / `电流` | 电流 |
| time | `time` / `时间` | x 轴：时间 |

`capacity` 列再细分：含 `disch`/`放电` 为放电容量，含 `charg`/`充电` 为充电容量。
单位从表头括号 `(mAh/g)`、`(V)`、`(%)` 提取；无括号则单位为空，交由人工补写。

## 2. 默认成图启发式

对每张数据表（按文件名字典序处理，保证确定性）：

- 含 `voltage` 列 → 生成**充放电电压曲线** pane：x=容量（无容量用时间），y=电压；
  有 `cycle` 列时按循环数分组，每个循环画一条折线。**该表不再重复出循环图。**
- 不含 `voltage` 但含 `cycle` + `capacity` → 生成**循环性能** pane：x=循环数，
  左 y=容量；有 `efficiency` 列时右 y=库仑效率（虚线）。

子图编号按 pane 生成顺序赋 `(a)(b)...`。布局默认水平并排（`layout: "h"`），
画布 1600×1000，四周留白 110/110/70/95。**这是默认起点，不是最终答案**：agent
必须人工核对列角色、单位、方向与子图顺序后编辑 `figure_spec.json`。

## 3. 图规范（figure_spec.json）

```json
{
  "title": "", "width_px": 1600, "height_px": 1000, "background": "#ffffff",
  "layout": "h",
  "panes": [
    {
      "id": "pane_cycling", "label": "(a)", "title": "Cycling performance",
      "x_axis": {"label": "cycle", "unit": null, "min": null, "max": null},
      "y_axes": [
        {"id": "y1", "side": "left", "label": "discharge_capacity(mAh/g)", "unit": "mAh/g"},
        {"id": "y2", "side": "right", "label": "coulombic_efficiency(%)", "unit": "%"}
      ],
      "series": [
        {"id": "s01", "label": "...", "x": [1.0, 2.0], "y": [198.2, 196.8],
         "y_axis": "y1", "color": null, "line_style": "solid",
         "evidence_id": "ev_001", "source_ref": "cycling.csv"}
      ]
    }
  ],
  "legend": {"show": true, "position": "top", "columns": 1}
}
```

约定：`min`/`max` 为 `null` 时由数据范围加 6% 留白后取 nice 刻度；`color` 为
`null` 时取固定调色板（ColorBrewer 类目色前 10 色）；`line_style` 支持
`solid/dashed/dotted/dashdot`。系列顺序即图例顺序（先 pane 后 series），保证
可复现。

## 4. 渲染映射

- 线性坐标映射 `pixel = px0 + (v - vmin)/(vmax - vmin) * (px1 - px0)`，无对数轴。
- 刻度用 1/2/5×10^k 的 nice step，从 `ceil(vmin/step)*step` 起，避免浮点漂移。
- 每条系列输出 `<path data-series data-evidence-id data-source-ref>`，首末点加
  `<circle>` 标记；图元与 evidence_map 通过 `data-evidence-id` 互指，可机器复核。
- 轴标签若已含单位（`(unit)` 或 `[unit]`）则不重复追加，避免
  `discharge_capacity(mAh/g) (mAh/g)` 这类冗余。

## 5. 证据溯源

每张表生成一条 evidence：`locator` 给出文件名、参与列、行范围；`quote` 为**逐字
表头与首 3 行原文**（保持源文件列顺序与分隔符）。`basis="data"` 表示数据列自动
构建；`status=confirmed` 表示列存在且数值可解析，仍需人工确认物理含义。OCR 来源
须把 `basis` 改为 `"ocr"` 并在 `sources` 标注需复核。
