# 共同字段字典与证据标准

本文件是 `sci-multi-doc-compare` 的字段体系与证据规范，供 Agent 抽取、对齐与复核时参考。字段键必须跨论文统一，取值规则必须一致，否则逐格对照无意义。

## 1. 核心字段组（缺省字段字典）

| 字段键 | 中文 | 统一定义 | 取值规则（跨论文一致） |
|---|---|---|---|
| `study_object` | 研究对象 | 论文研究的具体对象/体系/人群 | 取摘要或方法节首个明确对象表述，含物种/材料/人群界定 |
| `data_source` | 数据来源 | 数据集/语料/实验样本来源 | 含数据集名称、版本、样本量、划分方式 |
| `method` | 方法设置 | 核心方法与模型/基线 | 含模型名、基线、关键超参与处理流程 |
| `conditions` | 实验条件 | 对照设置、环境或处理条件 | 含对照组、剂量、温度、时间等可对齐条件 |
| `metric` | 评价指标 | 主要评价指标及计算口径 | 含指标名、计算口径、单位 |
| `conclusion` | 主要结论 | 结论方向与强度 | 保留方向（正/负/无差异）与强度表述，不放大 |
| `limitations` | 局限性 | 作者自述局限或适用范围 | 取 discussion/limitations 原文，无则 not_reported |

任务书（comparison-workorder.json）给出自定义 `fields` 时，以任务书为准；未给出时使用上表。

## 2. 可比性六维（定量综合门槛）

任何数值综合前，必须逐维判定以下六维可比性；任一关键维度不可比时，禁止混池定量综合：

| 维度 | 判定依据 | 可比条件 |
|---|---|---|
| `task` | 研究问题/目标是否同一 | 目标一致或等价 |
| `metric` | 评价指标名与口径 | 指标名与计算口径一致 |
| `units` | 数值单位 | 单位一致或已显式换算（换算因子须可复核） |
| `material` | 研究对象材料/样本类型 | 材料或样本类型一致 |
| `pollutant` | 污染物/待测物 | 污染物或待测物一致 |
| `budget` | 样本量/资源预算 | 样本量或预算口径可比 |

判定结果写入 `comparison_matrix.comparability`，每个维度 `comparable ∈ {true, false, null}`，`null` 表示未报告无法判定。不得把未报告当可比。

## 3. evidence_map 条目规范（证据溯源强化）

`evidence_map` 以 `字段 × 文档` 为粒度，每项必填以下键：

| 键 | 类型 | 含义 | 要求 |
|---|---|---|---|
| `value` | any | 该论文该字段的取值 | 随值记录，不加工 |
| `unit` | str/null | 数值单位 | 有则记录，无则 null |
| `metric` | str/null | 指标口径 | 有则记录，无则 null |
| `status` | str | 证据状态 | 五态之一（见下） |
| `confidence` | str | 置信度 | high/medium/low |
| `locator` | str | 原文定位 | 页码/区块/段落，如 `p3.col2.p12` |
| `paragraph_id` | str | 段落编号 | 跨文档可复算，如 `p3-para12` |
| `quote` | str | 逐字原文 | 必须逐字，不得改写 |
| `normalized_value` | obj/null | 归一化数值 | `{magnitude, unit, raw}`，由 align.py 生成 |
| `notes` | str/null | 提取备注 | 换算、口径说明等 |

证据状态五态：

- `reported`：原文明确报告；
- `not_reported`：原文未报告，不编造；
- `source_conflict`：同一文档内多处不一致或跨文档冲突，两侧都记录；
- `extraction_failed`：有内容但无法可靠提取（表格/图片/乱码），标人工接管位置；
- `noncomparable`：该维度与其他论文不可比，保留原值但禁止综合。

## 4. 结论一致性与冲突归因

`consistency.judgments` 每条含：

| 键 | 取值 | 说明 |
|---|---|---|
| `direction` | consistent / partially_consistent / conflicting / insufficient_evidence | 方向关系 |
| `strength` | agreement / partial / conflict / null | 关系强度 |
| `attribution` | {dimension, detail, evidence} | 冲突归因 |

归因维度 `dimension ∈ {sample, method, condition, metric, other}`，必须写明差异来自样本、方法、条件还是评价指标，并给出证据；无法归因时写 `other` 并放入 `pending_human`，不得强行解释。

## 5. 明确禁止

1. 禁止以单篇论文摘要冒充多文档比较——比较矩阵至少两篇，且逐格可对照。
2. 禁止混池不同数据集/单位/污染物/材料——必须先过可比性判定。
3. 禁止编造取值、单位、DOI、页码或原文——缺失写 `not_reported` 或 `pending_human`。
4. 禁止静默择一——冲突两侧都记录并标 `source_conflict`。
