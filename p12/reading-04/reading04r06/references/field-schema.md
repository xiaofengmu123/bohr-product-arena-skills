# 统一字段字典与可比性轴（对得齐 / 填得准）

本文件是 `sci-doc-compare` 的字段口径，供抽取、脚本校验与人工复核复用。字段值全部写入 `/app/work/documents.json`，每格遵守统一记录格式。

## 1. 单元格记录格式

每个字段值为一个对象：

```json
{"value": "取值", "unit": "单位或 null", "locator": "p3.col2.b12",
 "quote": "原文逐字片段", "status": "reported", "page": 3, "type": "text"}
```

- `status` 四态：`reported`（已报且有证据）/ `not_reported`（原文未报告）/ `low_confidence`（读得不准，附 note）/ `extraction_failed`（版式或 OCR 失败）。
- `reported` 必须同时给出非空 `value`、`locator`、`quote`；`metric` 与 `conclusion` 的 `unit` 必须随值记录。
- `locator` 规范：`p<页码>.<colN>.<b<区块>|para<段>|t<表>|f<图>|eq<公式>`，如 `p4.col1.b3`、`p6.t2.r5`。无法定位时写 `pN` 并在 `note` 说明。

## 2. 七字段字典

| key | 域 | 定义 | 单位 | 可比性轴 |
|---|---|---|---|---|
| `object` | object | 研究对象、材料、污染物或系统；归一为同一实体名 | 否 | material / pollutant |
| `dataset` | data | 数据来源、数据集版本、样本量、划分方式；口径随值 | 否 | task |
| `method` | method | 核心方法、模型、基线与实验设置 | 否 | task |
| `condition` | condition | 实验条件、对照设置、计算/实验预算或规模 | 否 | budget |
| `metric` | metric | 评价指标名称与统计口径 | 是 | metric / units |
| `conclusion` | conclusion | 主要结论方向、关系强度与关键数值 | 是 | metric |
| `limitation` | limitation | 作者自述或可识别的局限与未覆盖条件 | 否 | — |

取值规则：

- `object` 尽量归一实体名（如统一中文名或 IUPAC 名），但保留原文名在 quote；不同污染物不合并。
- `dataset` 记录“数据集名 + 版本 + 样本量 + 划分方式”，缺项逐项写 `not_reported`。
- `metric` 归一口径（如 accuracy / F1 / RMSE / 去除率），单位随值；同一指标名但口径不同要分开。
- `conclusion` 区分“方向”（显著/不显著、有效/无效、正相关/负相关）与“强度”（效应量、数值）；只转述原文，不外推。
- `limitation` 优先取作者自述局限；无自述则 `not_reported`，不代写。

## 3. 六可比性轴

| 轴 | 定义 | 来源字段 | 判定 |
|---|---|---|---|
| `task` | 研究任务/目标是否同一 | dataset, method | 归一后同值 → 可比 |
| `metric` | 评价口径是否同一 | metric | 名称与口径同 → 可比 |
| `units` | 单位是否同一 | metric, conclusion | 单位同 → 可比 |
| `material` | 材料/对象是否同一 | object | 同实体 → 可比 |
| `pollutant` | 污染物是否同一 | object | 同污染物 → 可比 |
| `budget` | 预算/规模是否同一 | condition | 同量级或同预算 → 可比 |

**顺序约束**：先做字段级对齐（七字段），再做条件级对齐（六轴）。任一致命轴不可比时，不把该组文档混入定量综合，只保留为“可比子集内比较”；未报告轴标 `unknown`，不默认可比。

## 4. 归一规则

- 归一用 `compare.py` 的小写 + 去多余空白；语义归一（同义名合并）由模型完成并记录在 `value` 的规范化写法中，原文保留在 `quote`。
- 数值结论保留单位；单位不同但可换算（如 mg/L 与 ppm）时，先换算再比，换算关系写进 `note`，不做隐式近似。
