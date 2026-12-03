# 电池数据契约与图面语法（battery-plot）

本页定义本 Skill 支持的三个图族、输入语义、figure_spec 结构与证据溯源规则。
所有规则都是"可复核"的：数据点、坐标轴、图例、图元证据必须一一对应。

## 1. 支持的图族

| plot_type | 输入粒度 | 必需字段 | X / Y |
|---|---|---|---|
| `gcd` | 点级长表 | Cycle、Branch、Voltage，以及充/放比容量或 Na 含量之一 | X=比容量/容量/Na 含量，Y=电压 |
| `cycle_performance` | 圈级汇总 | Cycle、Discharge Specific Capacity、Coulombic Efficiency | X=圈次，左 Y=放电比容量，右 Y=CE |
| `rate_capability` | 圈级汇总 | Cycle、Rate、Discharge Specific Capacity | X=圈次，Y=放电比容量，Rate 标注阶段 |

判定顺序：`gcd`（有 Branch+Voltage）优先于 `rate_capability`（有 Rate），
优先于 `cycle_performance`（有 Cycle+Discharge Specific Capacity）。
`case.json` 的 `plot_type` 只是回退提示，数据表结构才是权威。

## 2. 表头语义归一化

忽略大小写、首尾空格、`µ/μ` 与多余空白；别名后允许单位后缀（括号或斜线后）。
同一语义出现两列时记录 `__dup__` 冲突，不择一、不合并。

| Canonical field | 别名示例 |
|---|---|
| Sample | sample、sample name、cell、样品 |
| Cycle | cycle、cycle number、循环圈数、圈次 |
| Rate | rate、c-rate、倍率 |
| Branch | branch、充放电分支、分支、charge/discharge |
| Voltage | voltage、potential、电压、电位 |
| Charge Specific Capacity | charge specific capacity、充电比容量 |
| Discharge Specific Capacity | discharge specific capacity、放电比容量 |
| Coulombic Efficiency | coulombic efficiency、库仑效率、CE |
| Charge/Discharge Capacity | charge capacity、充电容量 / discharge capacity、放电容量 |

**绝对 Capacity 不映射成 Specific Capacity**：`Charge Capacity(mAh)` 与
`Charge Specific Capacity(mAh/g)` 是两个语义。GCD 的 X 列按
比容量 → Na 含量 → 绝对容量的顺序选用，并据实写轴标题。

## 3. CE（库仑效率）单位：不换算

- `ce_unit` 取 `case.json` 的 `data.semantics.ce_unit`，否则文本声明，否则默认 `percent`（旧契约）。
- `percent` 与 `fraction` 都**保留输入数值原样**，不乘 100、不除 100。
- `fraction` 时右轴标题写 `Coulombic efficiency`（不写 %），`percent` 时写 `Coulombic efficiency (%)`。
- 不能按数值大小猜单位；歧义写入 `uncertainty`。

## 4. 数值与行序

- `_to_float` 严格：`--`、`N/A`、`2.5 V`、布尔、无穷、NaN 都不是有效绘图数值，
  记录行号与原始值，不抽取数字、不置 0、不插值。
- 保留原始行序：GCD 按 Sample+Cycle+Branch 分组后**不按电压/容量排序**；
  cycle 图按输入顺序连线，非单调 Cycle 不自动排序。
- 禁止自动去重、补值、降采样；重复或歧义写入 `uncertainty` 或 `pending_human`。

## 5. figure_spec.json 结构

```json
{
  "case_id": "...",
  "specs": [
    {
      "plot_type": "gcd|cycle_performance|rate_capability",
      "source_ref": "data.csv",
      "title": "...",
      "figure": {"width_px": 1600, "height_px": 1000, "margin": {...}},
      "axes": [
        {"id": "x", "label": "...", "include_zero": true},
        {"id": "y1", "label": "...", "include_zero": false},
        {"id": "y2", "label": "...", "include_zero": false}
      ],
      "series": [
        {"id": "s_0", "label": "...", "color": "#...", "style": "line|symbol_line",
         "axis": "y1|y2", "points": [[x, y], ...],
         "source_ref": "data.csv", "evidence_id": "ev_..."}
      ],
      "legend": {"show": true, "title": "..."}
    }
  ]
}
```

改数据只改 `points`，改样式只改 `color/style/axes`，重跑
`python scripts/main.py render` 即重绘，无需整图重做。

## 6. SVG 图面语法

- 画布、绘图区、坐标轴、系列、图例、脚注各为独立 `<g>` 分组，`id` 稳定。
- 每个系列组带 `data-evidence-id` 与 `data-source-ref`，图元可机器复核到证据。
- 轴刻度由 `_nice_ticks` 生成"好看"值；整数刻度绝不把 `50` 写成 `5`。
- 双 Y（cycle_performance）：容量绑定左 Y、CE 绑定右 Y，符号+连线；
  容量实心点、CE 空心点，图例按"样品+指标"成对表达。
- 图例位于右侧，右边距随最长标签自动加宽，避免文本被裁切；超过 16 项截断并注明。

## 7. 证据溯源（硬要求）

- `evidence_map` 每条必须含 `locator`（file/sheet/rows）与 `quote`（表头+前 3 行逐字）。
- `status` 五态：`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`。
- 每条系列（图元）经 `evidence_id` ↔ `provenance` ↔ `evidence_map` 互指，
  任一结论都能定位回源文件与数据行。
