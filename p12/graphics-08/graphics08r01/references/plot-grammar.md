# 样本计数与误差线：图面语法与数据模型

本文规定本 Skill 的 `figure_spec.json` 数据模型、图面语法与证据溯源格式。
渲染器（`scripts/core_impl.py`）与校验器（`validate` 子命令）以此为准。

## 1. 图面语法（bar + errorbar）

图型固定为「分类柱状图 + 垂直误差线」，适用生物实验样本计数类结果：

- 横轴：离散组别（组别标签）；纵轴：数值（计数/量纲），线性刻度。
- 每个组别一根柱，柱高 = 均值；柱顶向上下各延伸一条误差线，
  端点加水平短帽（cap）。
- 计数类数据默认 `force_zero=true`，纵轴从 0 起画，避免截断夸大差异。
- 若 case.json 提供 `significance` / `comparisons`（如
  `[{"pair":[0,1],"label":"**","y":30}]`），在对应两组上方画显著括号与标记；
  未提供则**绝不编造**显著性标记。

图层（SVG `<g id=...>`）顺序与语义：

| 图层 | 内容 | 可追溯属性 |
|-|-|-|
| background | 白底 | - |
| grid | 水平网格线 | - |
| axes | 左、下坐标轴 | - |
| yticklabels | 纵轴刻度数字 | - |
| bars | 柱体 `rect` | `data-evidence-id`=均值证据 |
| errorbars | 竖线 + 上下帽 `line` | `data-evidence-id`=误差证据 |
| vallabels | 柱顶数值标注 | `data-evidence-id`=均值证据 |
| significance | 显著括号与标记 | - |
| xlabels | 横轴组别 `text` | `data-evidence-id`=组别证据 |
| axislabels | 横/纵轴标题 | 纵轴标题 `data-evidence-id`=单位证据 |
| title | 图题 | - |
| legend | 误差说明（如 `Mean ± SD (n=5)`） | - |

## 2. figure_spec.json 模型

```json
{
  "schema": "sample-count-errorbar/1.0",
  "chart_type": "bar",
  "title": "菌落计数与误差线",
  "x_label": "处理组",
  "y_label": "菌落数",
  "unit": "CFU",
  "y_label_display": "菌落数 (CFU)",
  "force_zero": true,
  "show_values": true,
  "series": [
    {"group": "对照", "mean": 12.3, "error": 2.1, "n": 5,
     "error_type": "sd",
     "evidence_ids": {"group": "ev_g001", "mean": "ev_m001",
                      "error": "ev_e001", "n": "ev_n001"}}
  ],
  "significance": [],
  "error_caption": "Mean ± SD (n=5)"
}
```

- `error_type`：`sd`（样本标准差）/ `sem`（标准误）/ `ci`（置信区间）；
  由列名或 case.json 声明推断，未知时保守标 `sd` 并在 evidence 里注明依据。
- `n` 未知时置 `null`，legend 不写 n，不臆造样本量。
- 改动任意数值后重跑 `render` 即重绘，是「改数据可重绘」的实现方式。

## 3. 抽取：数据来源优先级

1. `case.json` 内嵌结构化数据（`data`/`table`/`series`/`values`，或
   平行数组 `{"group":[...],"mean":[...],"sd":[...],"n":[...]}`）。
2. `/input` 下材料文件：CSV / TSV / JSON / Markdown 表格。
3. `task.md` 中的 Markdown 表格。
4. 文本兜底：正则识别 `标签 (n=5): 12.3 ± 2.1` 式行。

列识别：`group/condition/treatment/组/处理` 等为组别列；
`mean/average/均值` 为均值；`sd/std/sem/se/ci/误差` 为误差；
`n/count/replicates/样本数` 为样本量。**原始重复计数**（`rep1,rep2,rep3`
或 `n1,n2,n3` 等多列纯数值）自动计算 `mean=statistics.fmean`、
`error=statistics.stdev`（样本 SD，ddof=1）、`n=有效列数`。

## 4. 证据溯源规范（本版强化点）

`evidence_map` 每条至少含：

```json
{
  "id": "ev_m001",
  "claim_kind": "mean_value",
  "claim": "「对照」组均值为 12.3",
  "source_ref": "case.json",
  "locator": {"file": "case.json", "row": 2, "column": "mean"},
  "quote": "12.3",
  "status": "confirmed",
  "basis": "table",
  "maps_to": ["bar_0", "vallabel_0"],
  "notes": ""
}
```

- `locator` 是结构化定位（文件 + 行/列，或 anchor）；`quote` 是来源中
  **逐字原文**（数值格/文本片段）。二者缺一，`validate` 报错。
- `claim_kind`：`group_label | mean_value | error_value | sample_size |
  unit | axis_label | title | significance | error_type`，比单层「entity」
  更细，可独立复核每个数值结论。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，
  notes 写推理）、`pending_human`、`conflict`（两个来源不一致，都记录）、
  `not_reported`（材料未记载，用于显式负向核验，如「无 n」「无单位」）。
- `basis`：`table`（表格格值）/ `derived`（由原始重复计数计算，notes 写
  计算式）/ `text`（文本抽取）/ `ocr`（OCR，需人工复核）。
- `maps_to` 指向 SVG 元素 id；渲染器把 `data-evidence-id` 写回图元，
  图元与证据双向可追溯。`provenance` 反查：`element -> evidence_id`。

## 5. 导出与降级

- SVG：本包直接写出，UTF-8 全量文本，分层可编辑，任何浏览器可打开。
- PNG：优先 `rsvg-convert` / `inkscape`（真实文本栅格化）；两者都缺时用
  内置位图栅格化器（`zlib` 编码 PNG），非 ASCII 字符显示为占位符，
  `font_check=bitmap` 并写入 degradations，**不假装正常**。
- PDF：本包直接写出最小向量 PDF（Helvetica/WinAnsi，含 ± × ° μ），
  CJK 文本降级为 `?`，degradations 标注；SVG 始终是文本保真源。
- 外部渲染器失败、栅格化失败都保留 SVG 源文件并如实记录 failed，不伪造产物。
