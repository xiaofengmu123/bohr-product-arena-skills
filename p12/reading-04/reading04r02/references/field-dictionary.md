# 字段字典与对齐规则（field dictionary）

本文件是 `sci-multidoc-compare` 的字段口径单一事实来源。所有比较矩阵的列、取值规则、可比性判定与冲突归因都以本字典为准；当多篇论文用词不同时，先映射到本字典再逐格对照。

## 1. 统一字段（列）定义

| 字段 | 定义 | 取值规则（口径） |
|---|---|---|
| `source_document_id` | 论文唯一标识 | 必须来自 `comparison-workorder.json`，原样保留；多版本论文以该 id 为准 |
| `task` | 论文声明的目标/去除对象 | 逐字引用论文目标句；吸附、光催化降解、Fenton、吸附-降解复合等分别标注 |
| `material` | 吸附剂/催化剂材料 | 记录化学名、掺杂、形貌、合成来源；同族材料才可合并，异族必须分行 |
| `pollutant` | 目标污染物/染料 | 记录染料/污染物名 + CAS/化学式（若给出）；**不同染料绝不合并** |
| `dataset` | 样本/数据集 | 来源、初始浓度、体积、投加量、批次、平行样；单位随值记录 |
| `method` | 方法/机制/分析 | 机理、反应器、检测方法（UV-Vis 波长等）、模型拟合（Langmuir/Freundlich、拟一/二级） |
| `conditions` | 实验条件 | pH、温度、时间、光源、催化剂用量等，归一单位后记录 |
| `metric` | 主评价指标 | 去除率 %、吸附容量 qmax mg/g、速率常数 k min⁻¹ 等；**指标口径（分子/分母）随值记录** |
| `units` | 指标单位 | 与 metric 成对出现；% 与 mg/g 不可直接比较 |
| `budget` | 成本/资源预算 | 成本、能耗、材料成本、经济性评估；未报告写 `not_reported` |
| `conclusion` | 主要结论 | 方向（正/负/中性）+ 强度（如 "去除率 98%"），逐字或近逐字并附 quote |
| `limitations` | 论文自述局限/适用范围 | 只记录论文明说的局限，不替作者推断 |

## 2. 两级对齐（对得齐、填得准）

- **第一级：字段对齐。** 先把每篇论文的表述映射到上表字段；同名不同义必须拆开（如 "degradation" 指光催化还是生物降解）。
- **第二级：条件对齐。** 归一数据集版本、样本量、划分方式、基线模型、评价口径后，判定哪些论文在同一条件下可比、哪些只能在可比子集内比较。
- 每个单元格必须携带 `value / unit / metric_def / source_document_id / paragraph_id / page / locator / quote`，缺一不可；未报告用 `extraction_status=not_reported`，冲突用 `source_conflict`。

## 3. 可比性门控（合成前必须判定）

在数值汇总/结论合并**之前**，对以下六项逐项判定，verdict 取 `comparable | conditionally_comparable | noncomparable | unreported`：

1. `task`：是否为同一类去除任务；
2. `metric`：指标与口径是否一致（% vs mg/g vs k 不可比）；
3. `units`：单位是否已归一；
4. `material`：材料族是否一致（跨族不可合并）；
5. `pollutant`：是否为同一种污染物/染料（**不同染料绝不合并**）；
6. `budget`：成本口径是否一致。

**规则：** 只有六项全部 `comparable`（或明确为 `conditionally_comparable` 并写出可比子集）的单元格才允许定量综合；其余保留原样并记入 `uncertainty`，不得静默混池。

## 4. 结论一致性判定与冲突归因（说得清）

- 对可比单元格成对判定：`consistent`（方向与强度一致）/ `partially_consistent`（方向一致、强度不同）/ `conflicting`（方向相反或矛盾）。
- 冲突必须归因到且仅归因到：`sample`（样本/数据集不同）、`method`（方法不同）、`condition`（实验条件不同）、`metric`（指标口径不同）、`unreported`（无法归因）。
- 每一条归因结论都要给 `locator + quote` 支撑；无法归因的冲突记入 `uncertainty.conflicts`，不强行择一。

## 5. 证据模型（查得回）

- `locator` 建议格式：`doc{index}:p{page}.col{column}.b{block}` 或 `doc{index}:p{page}.¶{paragraph}`；OCR 来源标注 `source=ocr`。
- `paragraph_id` 采用 `doc{index}:p{page}:{段序}`，稳定可复算。
- 每条 `sources` 项至少含 `locator` 与逐字 `quote`；`quote` 必须是原文片段，不得改写或脑补。

## 6. 填充示例（示意，非正式案例）

### 6.1 单格填值（对得齐、填得准）

> 原文片段：「The maximum adsorption capacity (qmax) of methylene blue was 312.5 mg/g.」

| 键 | 值 |
|---|---|
| `value` | `312.5` |
| `unit` | `mg/g` |
| `metric_def` | `Langmuir qmax` |
| `source_document_id` | `paper-a` |
| `paragraph_id` | `doc0:p5:3` |
| `page` | `5` |
| `locator` | `doc0:p5.col1.b4` |
| `quote` | `The maximum adsorption capacity (qmax) of methylene blue was 312.5 mg/g.` |
| `extraction_status` | `reported` |

### 6.2 可比性门控（合成示例）

- `metric=removal efficiency`、`units=%`：两篇可比 → `comparable`；
- `metric=removal efficiency %` vs `metric=qmax mg/g`：口径不同 → `noncomparable`，不合并、不取平均；
- 一篇用 `methylene blue`、一篇用 `congo red`：`pollutant=noncomparable`，**不同染料不合并**；
- 未报告 pH 的一格 → `units`/`conditions=unreported`，保留为 `not_reported`。

### 6.3 冲突归因（说得清）

> 两篇同为「某材料去除 methylene blue」，一篇 98%、一篇 74%，均报 pH=7。差异归因示例：
> 初始浓度不同（25 vs 100 mg/L）→ 归因 `sample`，依据两篇的浓度句 `locator+quote`，判定 `partially_consistent`，不取平均、不掩盖。
