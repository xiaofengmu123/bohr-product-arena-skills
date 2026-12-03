# 统一字段字典与单元格记录格式（对得齐 / 填得准）

本文件是 `sci-multidoc-compare` 的字段口径。所有文档落到同一套 7 字段定义上，逐格对照才有意义。字段值写入 `/app/work/documents.json`，由 `scripts/main.py assemble` 装配为 `field_dictionary` + `matrix`。

## 1. 单元格记录格式（每个字段值一个对象）

```json
{
  "value": "取值",
  "units": "单位或 null",
  "dataset": "数据集名+版本或 null",
  "metric_basis": "指标口径或 null",
  "condition": "实验条件或 null",
  "locator": "p3.col2.b12",
  "paragraph_id": "p3.p4",
  "quote": "原文逐字片段",
  "status": "reported"
}
```

- `status` 四态：`reported`（已报且有证据）/ `not_reported`（原文未报告）/ `low_confidence`（读不准，附 `note`）/ `extraction_failed`（版式或 OCR 失败）。
- `reported` 必须同时给出非空 `value`、`locator`、`quote`；`metric` 与 `conclusion` 的 `units` 必须随值记录。
- **`source_document_id` 与 `paragraph_id` 为一等公民**（organizer revision v2）：每个单元格必须标注它来自哪篇文档、哪个段落，矩阵装配时原样保留。
- `locator` 规范：`p<页码>.<colN>.<b<区块>|para<段>|t<表>|f<图>|eq<公式>`；`paragraph_id` 用 `p<页码>.p<段落号>`。无法精确定位时写 `pN` 并在 `note` 说明。

## 2. 七字段字典（field_id 稳定，供矩阵与 CSV 引用）

| field_id | key | 名称 | 定义 | 单位 | 可比性轴 |
|---|---|---|---|---|---|
| F1 | object | 研究对象/材料 | 研究对象、材料、污染物或系统，归一为同一实体名 | 否 | material / pollutant |
| F2 | dataset | 数据来源/数据集 | 数据来源、数据集名+版本、样本量、划分方式 | 否 | task |
| F3 | method | 方法设置 | 核心方法、模型、基线与实验设置 | 否 | task |
| F4 | condition | 实验条件/预算 | 实验条件、对照设置、预算或规模量级 | 否 | budget |
| F5 | metric | 评价指标 | 指标名称与统计口径 | 是 | metric / units |
| F6 | conclusion | 主要结论/数值 | 结论方向、关系强度与关键数值 | 是 | metric / units |
| F7 | limitation | 局限性 | 作者自述或可识别的局限与未覆盖条件 | 否 | — |

## 3. 取值规则

- `object` 尽量归一实体名（统一中文名或 IUPAC 名），原文名保留在 `quote`；**不同污染物、不同染料不合并**。
- `dataset` 记录“数据集名 + 版本 + 样本量 + 划分方式”，缺项逐项写 `not_reported`。
- `metric` 归一口径名（accuracy / F1 / RMSE / 去除率等），单位随值；同名不同口径分开。
- `conclusion` 区分“方向”（显著/不显著、有效/无效、正/负相关）与“强度”（效应量、数值）；只转述原文，`may/suggest` 不写成事实。
- `limitation` 优先取作者自述；无自述则 `not_reported`，不代写。

## 4. 归一与单位

- 脚本归一 = 小写 + 去多余空白；语义归一（同义名合并）由模型完成并写入 `value` 的规范写法，原文保留在 `quote`。
- 数值结论保留单位；单位不同但可换算（mg/L ↔ ppm）时先换算再比，换算关系写进 `note`，不做隐式近似。
- 单位不可换算时判定该轴不可比，不强行合并。
