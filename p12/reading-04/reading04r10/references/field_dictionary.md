# 统一字段字典（field dictionary）

本字典用于把不同论文的字段落到同一套定义上（对得齐），并与 `scripts/core_impl.py` 内嵌的 `FIELD_DEFS` 完全一致。每格填写时都要带证据单元格：`value`（取值）、`status`（状态）、`locator`（source_document_id + paragraph_id/页码/区块）、`quote`（逐字原文）、`unit`（单位）、`dataset`（数据集）、`metric_spec`（指标口径）。

## 取值规则

- `value` 写原文的规范表达；**不**在填入时换算单位，原始单位原样记入 `unit`。
- 数值必须附 `unit`；百分比、mg/g、mg/L、μmol/g 等不得省略。
- `metric_spec` 记录指标的定义/公式/条件（如"24h 去除率""初始浓度 20 mg/L 下"），防止同名指标口径不同被误比。
- 同一论文内部同一字段有多个冲突取值时，`status=source_conflict`，`value` 写列表，两个取值分别附 quote 与 locator。
- 原文未报告的字段：`status=not_reported`，`value=null`，`quote=null`。
- 读不出/乱码/图片表：`status=extraction_failed`，`note` 写原因，进入 `uncertainty.low_confidence`。

## 字段分组

### identity（识别信息）
| id | 说明 | 必填 |
|---|---|---|
| paper_title | 论文标题 | 是 |
| authors | 作者 | 否 |
| year | 发表年份 | 否 |
| venue | 刊物/会议 | 否 |
| doi | DOI | 否 |

### scope（范围，对象与任务）
| id | 说明 | 必填 | 可比性维度 |
|---|---|---|---|
| research_object | 研究对象/材料体系 | 是 | — |
| research_task | 研究任务/目标 | 是 | task |

### data（数据）
| id | 说明 |
|---|---|
| dataset_source | 数据来源/合成方式 |
| dataset_version | 数据集版本 |
| sample_size | 样本量/重复数 |
| split_method | 数据划分/分组方式 |

### method（方法与条件）
| id | 说明 | 可比性维度 |
|---|---|---|
| method | 方法/模型/工艺 | — |
| baseline | 基线/对照设置 | — |
| material | 材料/吸附剂/催化剂 | material |
| pollutant | 污染物/染料/目标物 | pollutant |
| conditions | 实验条件(pH/温度/时间/浓度) | — |

### metric（指标）
| id | 说明 | 可比性维度 |
|---|---|---|
| metric | 评价指标 | metric |
| metric_value | 指标数值 | — |
| unit | 单位 | units |
| metric_spec | 指标口径/公式/定义 | — |
| budget | 预算/用量/剂量/成本 | budget |

### conclusion（结论）
| id | 说明 |
|---|---|
| main_conclusion | 主要结论 |
| conclusion_direction | 结论方向：positive/negative/neutral/mixed |
| conclusion_strength | 结论强度：strong/moderate/weak |
| limitation | 局限性 |

## 证据单元格结构（document_record_<id>.json）

```json
{"value": null, "status": "not_reported", "locator": null, "quote": null,
 "unit": null, "dataset": null, "metric_spec": null, "note": null}
```

`status` 四态：`reported` / `not_reported` / `source_conflict` / `extraction_failed`。locator 建议格式：`<source_document_id>:p<页码>:para<段号>` 或 `<source_document_id>:<区块>`，务必带上 source_document_id，保证跨文档可回溯。
