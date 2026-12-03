# 共同字段字典与可比性规则

本字典是 `scripts/compare.py` 内置 `COMMON_FIELDS` 的人工可读版，供逐篇抽取（阶段 1）与复核（阶段 3）使用。二者须保持一致；改字段时同时更新脚本。

## 1. 共同字段（13 项，覆盖七组）

| field_id | 中文名 | 是否门控 | 取值规则 |
|---|---|---|---|
| task | 任务口径 | 是 | 比较针对的任务/目标（如去除率、降解率、吸附容量）。不同任务不可合并。 |
| metric | 评价指标 | 是 | 指标名与定义（如去除率(%)、平衡吸附量 qe(mg/g)）。口径不同不可合并。 |
| units | 单位 | 是 | 指标值的物理单位。不一致须先换算，换算不可行标 noncomparable。 |
| material | 材料 | 是 | 研究对象材料/吸附剂/催化剂名称与配方。不同材料只在可比子集比较。 |
| pollutant | 污染物/染料 | 是 | 目标污染物或染料名称。不同污染物或染料不合并。 |
| budget | 用量/预算 | 是 | 投加量、剂量、成本或预算（含数值与单位）。口径不同不可合并。 |
| research_object | 研究对象 | 否 | 被研究系统/材料/过程的对象描述。 |
| data_source | 数据来源 | 否 | 数据集名称、版本、来源文献或采集方式。 |
| sample | 样本 | 否 | 样本量、规模、划分方式与对照设置。 |
| method | 方法 | 否 | 制备/实验/建模方法设置与关键参数。 |
| conditions | 实验条件 | 否 | 温度、pH、时间、浓度、光照等条件。 |
| main_conclusion | 主要结论 | 否 | 结论，含 direction（positive/negative/mixed/neutral）与 strength。 |
| limitations | 局限 | 否 | 作者声明的局限、适用条件与未覆盖情形。 |

## 2. 单元格（cell）取值规则

每格至少写 `value`；关键数值必须同时给 `unit`；每条结论必须给 `direction`/`strength`；所有 reported 格必须给 `quote` 与 `locator`/`paragraph_id`。

```json
{"value": "去除率(%)", "unit": "%", "quote": "removal rate (%)",
 "locator": "p3.col2", "paragraph_id": "p3.para7",
 "direction": null, "strength": null}
```

- `locator`：页码/区块定位（如 `p3.col2.b12`），可回到原文具体区块。
- `paragraph_id`：段落定位（如 `p3.para7`），满足"精确 source_document_id + paragraph_id"的复核要求。
- `quote`：**逐字**原文片段，不做转述；非英文文献保留原文语言。
- 未报告的字段不写 value（留 `null`），由 compare.py 判 `not_reported`，不得猜测补齐。

## 3. 逐篇抽取文件格式（阶段 1 产物）

路径：`/app/work/extractions/<source_document_id>.json`，每篇一份。

```json
{
  "source_document_id": "doc-1",
  "document_path": "materials/paper-a.pdf",
  "extraction_status": "ok",
  "fields": { "task": {...}, "metric": {...}, "main_conclusion": {...} },
  "notes": "该文未报告光照条件"
}
```

`extraction_status` 取 `ok | partial | failed`；`failed` 时该篇所有格判 `extraction_failed`。

## 4. 可比性门控与合成规则

六项门控（task/metric/units/material/pollutant/budget）构成每篇的"门控签名"：

1. 相同签名且 ≥2 篇 → 同一 `pool`（可比池），仅在池内做定量综合。
2. 签名含缺失值 → 该篇列入 `noncomparable_documents`，不参与任何池。
3. 单篇独占一池 → 标 `single_document`，只作单文档摘要，不构成多文档比较。
4. 跨池不合并：**不得池化不同数据集或不同染料**；不同材料/污染物/指标口径保持分离。
5. 池内结论 direction 不一致 → 记录 `source_conflict`，双方 quote 都保留，并给 candidate_attribution（method/conditions/sample/budget/metric 差异）。

## 5. 证据状态与不确定性代码

- `reported`：有 value + quote + locator/paragraph_id。
- `low_confidence`：有 value 但 quote 或定位缺失。
- `not_reported`：无 value，写入 `uncertainty.not_reported`。
- `extraction_failed`：该篇抽取失败，写入 limitations，不猜测。
- 冲突双方标 `source_conflict`，写入 `uncertainty.conflicts`。

## 6. 合成输出示例说明（仅示意，非正式结果）

正式结果在 `result.json`；本字典不预设任何论文的具体数值，所有取值必须来自实际抽取。
