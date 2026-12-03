# 统一字段字典与可比性规则

本文件与 `scripts/main.py` 中的 `FIELD_DICTIONARY` / `COMPARABILITY_DIMENSIONS` 保持一致，是"对得齐"的落点：所有论文都抽到同一套字段定义上，逐格对照才有意义。

## 1. 统一字段（12 个，`comparison.field_definitions`）

| 字段 key | 中文名 | 抽取口径（取值规则） |
|-|-|-|
| `object` | 研究对象 | 论文研究的目标对象/系统；写"什么被研究"，不写结论。 |
| `material` | 材料/吸附剂 | 材料身份：名称、CAS、纯度、来源、制备/改性方式；多组分逐项列出。 |
| `pollutant` | 目标物/污染物 | 被去除/转化的目标物（染料、重金属、抗生素、有机物）及初始浓度范围。 |
| `data_source` | 数据来源 | 数据/样本来源、样本量 n、采集与预处理、空白与重复设置。 |
| `method` | 方法设置 | 实验/计算方法、检测手段、仪器与关键设置；同义方法归一（如 XRD、BET 用标准缩写）。 |
| `conditions` | 实验条件 | pH、温度、剂量、时间、初始浓度、共存物等，逐项记录数值与单位。 |
| `metric` | 评价指标 | 报告的指标名（去除率、吸附容量、速率常数、回收率等）；口径不同不得合并。 |
| `units` | 单位 | 指标单位（%、mg/g、min^-1、mol/L 等）；无量纲记 `dimensionless`，缺失记 `unreported`。 |
| `metric_definition` | 指标口径 | 平衡 vs 动力学、归一化基准（单位质量/单位面积/单位摩尔）、是否扣空白、误差口径。 |
| `budget` | 预算/成本 | 资源投入：剂量、催化剂负载、成本、能耗、处理量、再生次数；不可得记 `unreported`。 |
| `conclusion` | 主要结论 | 结论方向（正向/负向/无效）与强度（数值 + 限定词），保留原文语气。 |
| `limitation` | 局限性 | 作者自述或可由条件判定的局限（适用浓度、稳定性、规模化、真实水体外推）。 |

## 2. 单元格取值规则（"填得准"）

- 每个 `cell` 只写它标注的那篇论文的取值；`evidence` 必须回到 `source_document_id` + `paragraph_id` + `locator` + 逐字 `quote`。
- 单位与口径随值记录在 `unit` / `metric_definition`，不从其他论文借口径。
- 状态四态：`reported`（有原文依据）/ `not_reported`（论文确实未报）/ `source_conflict`（同论文多处或跨源冲突）/ `extraction_failed`（PDF 读不出）。
- 数值归一：同类单位先换算到同一基准再比较，换算过程写入 `metric_definition`；不跨单位硬比。

## 3. 可比性判定（六维，`comparison.comparability.checks`）

定量合成前逐维判定，任一维不可比就不得混池：

| 维度 | 看哪些字段 | 判定标准 |
|-|-|-|
| `task` | object, metric | 研究对象与测量目标是否同一问题。 |
| `metric` | metric, metric_definition | 指标名与计算口径是否一致（去除率≠吸附容量≠速率常数）。 |
| `units` | units | 单位可归一或已归一。 |
| `material` | material | 材料身份可视为同类（不同制备路线/掺杂量要标子集）。 |
| `pollutant` | pollutant | 目标物与浓度区间是否同族（不同染料/污染物不可混池）。 |
| `budget` | budget | 资源投入口径可比（剂量/成本/能耗按同一基准）。 |

结论记 `comparable=true`（全量可比）、`comparable_subset=true`（仅在标出的子集内可比）、二者皆 false（不可比/未报告）并给出 `reason`。不可比与未报告条目分别进入 `noncomparable` / `unreported`，保留原样不删除。

## 4. 结论一致性与冲突归因（"说得清"）

- `consistency.judgments[].verdict`：`consistent` / `partially_consistent` / `conflicting` / `not_comparable` / `insufficient_evidence`。
- 冲突或部分一致必须归因，`attribution` 取以下之一或组合：
  - `sample`：样本/数据集/浓度区间不同；
  - `method`：实验或计算方法、检测手段不同；
  - `conditions`：pH、温度、剂量、时间、共存物等条件不同；
  - `metric`：指标或口径、单位不同（此类应优先判"不可比"而非"冲突"）。
- 无法归因的冲突写入 `consistency.conflicts` 与 `pending_human`，不强行择一、不静默丢弃。

## 5. 跨文档证据卡片（"查得回"）

`result.sources[]` 每项含 `source_document_id`、`paragraph_id`、`locator`（如 `doc-a.pdf p3.col2.b12` 或表格单元格坐标）、逐字 `quote`，可加 `page`/`type`（`text`/`table`/`figure`/`ocr`）。他人可按 `locator` + `quote` 复算；扫描件/OCR 标 `type=ocr` 并降置信。
