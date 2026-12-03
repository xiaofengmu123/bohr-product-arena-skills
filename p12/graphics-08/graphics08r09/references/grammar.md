# 图面语法与契约字段（复用规范）

## 1. figure_spec.json 字段

```json
{
  "kind": "bar_errorbar",
  "title": "图标题（可空）",
  "x_label": "横轴标题",
  "y_label": "纵轴标题（含单位）",
  "error_bars": "sd | sem | ci | none",
  "show_points": true,
  "show_n": true,
  "series": [
    {"label": "分组名", "values": [12, 14, 11, 13],
     "n": 4, "mean": 12.5, "sd": 1.29, "sem": 0.65, "ci95": 2.06,
     "evidence_id": "ev_001", "source_ref": "data.csv"}
  ]
}
```

- 有 `values` 缺统计量时，管线自动计算 mean/SD/SEM/CI（SD 用 n-1，CI 用 95% 双侧 t）。
- 只给汇总（n/mean/sd/sem/ci）时直接用，不虚构原始观测。
- `subgroups`（可选）把一组内拆多根柱，渲染为分组柱状图并自动加图例。
- `has_data` 由渲染器判定：无有效均值时 SVG 标注「未提取到可绘图数据」。

## 2. 统计口径（core.py）

- mean = Σx/n；SD = √(Σ(x-mean)²/(n-1))，n=1 时 SD=0 且标注不可靠。
- SEM = SD/√n；95% CI = SEM × t_{n-1,0.975}（t 临界值内置查表，df>1000 用 1.962）。
- 柱状图 y 轴必须含 0（面积语义）；散点与 n 标注用于呈现真实样本量。

## 3. 契约字段语义

| 字段 | 含义 |
|-|-|
| `case_id` | 从 case.json 读取，缺失填 `unknown` |
| `status` | `complete`（有图+导出+无错）/ `partial` / `failed` |
| `primary_outputs` | 主产物清单 |
| `editable_source_files` | 可编辑源（SVG：layers=true，editable_text=true） |
| `export_files` | PNG/PDF 参数：宽高、dpi、color_space、font_check、tool、note |
| `provenance` | 图元→证据映射，`element` 等于 SVG 的 `data-evidence-id` |
| `evidence_map` | 每条含 `locator` + `quote`，status 五态见下 |
| `sources` | 材料清单与用途 |
| `uncertainty` | 缺口/歧义/降级说明，禁止静默省略空数组 |
| `change_log` | 时间戳 + action + detail |

`evidence_map.status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，
notes 写推理）、`pending_human`（需人工）、`conflict`（多来源不一致，都记录）、
`not_reported`（材料未记载，用于显式负向核验「无单位/无时间点」）。

## 4. 配色与可复用预设

- 色板（色盲友好，Okabe-Ito 顺序）：`#0072B2 #E69F00 #009E73 #D55E00 #CC79A7
  #56B4E9 #F0E442 #000000`，按序列顺序取色，不随机。
- 散点统一深灰 `#111111`、误差线深灰、柱体描边同色加深；白底、无网格线（仅浅灰
  参考线），保证期刊白底清晰。
- SVG 文字为真实 `<text>` 层（可编辑）；PNG 为栅格（font_check=rasterized）。

## 5. 边界与维护

- 一个 Skill 只做「样本计数与误差线」一类图；抽象过度会同时降低成功率与可复核性。
- 只依赖 Python 标准库；外部渲染器经 subprocess 调用，缺时走纯标准库降级。
- 不预写正式答案、不伪造评测分数、不虚构引用/DOI/数值。
