# sci-multidoc-compare · 字段字典与可比性规则

本文件是 `SKILL.md` 的配套规范，是字段定义、取值规则、可比性闸门、一致性判定与证据卡片的**唯一口径来源**。抽取顺序固定，保证重复运行结果一致；新论文加入时只增行、不改字典。

## 1. 共同字段字典（对得齐）

逐篇抽取前先建字典；每篇论文的原文表述都映射到同一字段，并记录映射规则。字段组共 7 组：

| 字段 | 定义 | 取值规则 |
|---|---|---|
| `object` | 研究对象/系统/问题 | 写对象名称与界定条件，如 "某催化剂在 X 条件下" |
| `data` | 数据来源/样本量/版本/划分方式 | 记录数据集名、版本、样本量、训练/测试划分、是否同分布 |
| `method` | 模型/算法/基线/训练设置 | 记录方法名、关键超参、对照基线；缩写首次展开 |
| `condition` | 实验条件/环境/设置 | 记录温度、浓度、设备、批次等会影响可比性的条件 |
| `metric` | 评价指标+单位+口径定义 | 指标名、单位、计算口径（如 accuracy(%) vs AUC）；口径不同即不同字段值 |
| `conclusion` | 主要结论的方向与强度 | 只记方向（提高/降低/无差异）与强度（显著/趋势/不显著），不夸大 |
| `limitation` | 作者自述局限 | 逐字或转述并附证据；无自述则标 `not_reported` |

映射规则示例：把 "precision achieved 92.3%" 归一为 `metric.value=92.3, metric.unit=%`；把 "优于基线 3.1 个点" 归一为 `conclusion.value=improvement, conclusion.strength=3.1pp` 并附基线名。

## 2. 取值规则（填得准）

- 每个单元格 = `value` + `unit` + `dataset` + `metric 口径` + `对照设置` + `evidence[]`。缺一项即显式标 `not_reported`。
- **不跨单位、不跨数据集、不跨染料、不跨口径池化**：单位不同先换算并记录换算系数；数据集/染料/口径不同只并列展示，不合并求均值。
- 数值必须随来源页与逐字 quote 一起记录；转写数值不得改动小数点与量纲。

## 3. 证据卡片（查得回）

每张卡片至少含：

```json
{
  "source_document_id": "工作单给定的文档 id，如 paper-A",
  "paragraph_id": "原文段落/区块 id，如 p3.col2.b12 或 §2.1.para3",
  "locator": "p<页>[.col<栏>][.b<块>][.para<段>]",
  "quote": "逐字原文片段（非改写）",
  "page": "页码（整数或字符串）",
  "type": "text | table | figure | caption | ocr",
  "field": "该证据支撑的字段名"
}
```

- `quote` 必须逐字，不得改写；`paragraph_id` 与 `locator` 同时给出，便于复算与抽样核对。
- 一条差异结论必须附**双方**证据卡片，任何一方缺证据即标 `low_confidence`。

## 4. 可比性闸门（说得清）

定量综合（合并数值、算平均/差异）之前，6 项必须逐项判定并记录：

| 维度 | 判据 | 不通过时的处理 |
|---|---|---|
| `task` | 研究任务/问题是否同一 | 不同任务不合并，各自成列 |
| `metric` | 指标名与口径是否一致 | 口径不同只并列，不合成 |
| `units` | 单位是否一致（或可无损换算） | 换算并记录系数；不可换算则标 `non_comparable` |
| `material` | 材料/体系是否同一 | 不同材料/染料不池化 |
| `pollutant` | 污染物/目标物是否同一 | 不同目标物分别报告 |
| `budget` | 训练/计算/成本预算是否同量级 | 预算不同仅同预算子集可比 |

判定结果写入 `comparison_matrix.comparability.gate[]`，每项含 `dimension / pass / note`。任一项不通过即进入**可比子集**模式：只在通过的维度内比较，其余标 `non_comparable` 并保留原文值。

## 5. 一致性判定与冲突归因

结论判定三档：

- `consistent`：方向与强度一致（同一字段下多篇一致）；
- `partially_consistent`：方向一致但强度/口径不同；
- `conflict`：方向相反或结论互斥。

冲突必须归因到四轴之一并附证据：`sample`（样本/人群/数据集差异）、`method`（方法/模型差异）、`condition`（实验条件差异）、`metric`（指标/口径差异）。归因写清"差异来自哪篇的哪一条件"，不臆测；无法归因标 `unattributed` 并进入 `pending_human`。

冲突记录格式：

```json
{
  "field": "metric",
  "docs": ["paper-A", "paper-B"],
  "values": [{"source_document_id": "paper-A", "value": 92.3, "unit": "%", "evidence": [...]},
             {"source_document_id": "paper-B", "value": 0.87, "unit": "AUC", "evidence": [...]}],
  "attribution": "metric",
  "explanation": "A 报 accuracy(%)，B 报 AUC，口径不同，不可直接比"
}
```

## 6. 字段状态与输出约定

每个字段四态之一：`reported`（有值有证据）、`not_reported`（原文未报告，写入 `uncertainty.not_reported`）、`source_conflict`（多来源冲突，写入 `uncertainty.conflicts` 并标 `source_conflict`）、`low_confidence`（有值但证据弱，写入 `uncertainty.low_confidence`）。

- `result.json` 的 contract 字段逐一对齐；缺值必须出现在 `not_reported`/`pending_human` 中并给理由，否则 `verify.py` 判失败。
- `change_log.seq` 单调递增，每次落盘追加一条；字段字典与抽取顺序固定，重复运行结果一致。
