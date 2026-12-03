# 共同字段字典（Field Dictionary）

本文档是 `scripts/core_impl.py` 中 `FIELD_DICTIONARY` 的可读版本，用于统一多篇论文的字段口径（评分点「对得齐 / 填得准」）。Agent 抽取时按此字典回填，脚本按此字典做归一化与可比性门控。

## 字段总览

| 键 | 中文名 | 是否门控 | 取值类型 | 说明 |
|---|---|---|---|---|
| task | 任务类型 | 是 | 文本 | 比较/处理任务类型（光催化降解、吸附去除、催化还原等） |
| object | 研究对象 | 否 | 文本 | 被研究/被去除的对象 |
| pollutant | 污染物 | 是 | 文本 | 具体污染物或染料名称，规范到同一拼写 |
| material | 材料 | 是 | 文本 | 吸附/催化/去除材料及配方 |
| method | 方法 | 否 | 文本 | 去除/合成/表征方法与关键设置 |
| conditions | 实验条件 | 否 | 文本 | pH、温度、投加量、浓度、时间、光源 |
| metric | 评价指标口径 | 是 | 文本 | 指标口径（去除率、吸附容量、速率常数等） |
| units | 单位 | 是 | 单位 | 结果指标单位，必须随值记录 |
| result | 主要结果值 | 否 | 数值 | 主要定量结果（数值 + 单位） |
| budget | 投加量/成本预算 | 是 | 数值 | 材料投加量或成本预算 |
| data_source | 数据来源 | 否 | 文本 | 数据集、样本、批次与版本 |
| conclusion | 主要结论 | 否 | 文本 | 结论方向与强度（正向/负向/混合） |
| limitations | 局限性 | 否 | 文本 | 论文自述局限与适用边界 |

## 单元格四态（每格必须且只能有一个）

- `reported`：有值，且带 `locator + quote + paragraph_id` 证据。
- `not_reported`：论文确未报告该字段，不猜测。
- `source_conflict`：同一文档内两处来源互相矛盾（两处都记录）。
- `extraction_failed`：有该信息但读不出（扫描页、乱码字体、图片型表格）。

## 两级对齐（核心方法）

1. **第一级：字段口径对齐。** 把每篇论文自述的术语映射到上表共同字段，映射别名见 `core_impl.py` 的 `aliases`。同一字段不同论文不同叫法时，写归一值而非原始叫法。
2. **第二级：取值可比性对齐。** 六项门控字段（task / metric / units / material / pollutant / budget）归一后取签名：
   - 签名完全一致 → `comparable`（可定量合并）；
   - 部分文档签名一致 → `comparable_subset`（只在可比子集内合并）；
   - 无一可比子集 → `noncomparable`（不合并，逐格保留原值）。

## 单位规范化（尽力而为，不猜测）

`parse_quantity` 只处理确定可解析的量，如 `95%` → `percent:95`、`120 mg/g` → `mg_per_g:120`、`1.5 g/L` → `g_per_l:1.5`。解析失败返回 `None`，由 Agent 显式写 `normalized_value`。常见规范名：`percent`、`mg_per_g`、`g_per_l`、`mg_per_l`、`mol_per_l`、`min`、`h`、`nm`、`um`、`ph`、`deg_c`。

## 填写规则

- 每个 `reported` 单元格必须带 `evidence` 数组，每项含 `paragraph_id`、`locator`、`quote`（逐字原文）、可选 `page`。
- 数值必须带单位；口径必须随值记录；数据集/批次随值记录。
- 冲突不静默择一：同一字段两处不一致时 `status=source_conflict`，两处都写进 `evidence`。
