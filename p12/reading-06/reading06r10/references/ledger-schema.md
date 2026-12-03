# 复现台账（repro ledger）Schema 说明

台账是 SKILL.md 定义的中间表示，位于 `/app/work/repro_ledger.json`。它是「论文声明」与「result.json 结论」之间的强制检查点：一条结论只有在台账中证据链闭合后，才能写进 result.json 对应契约字段。

## 1. 顶层结构

```json
{
  "schema_version": "1.0",
  "case_id": "string",
  "items": []
}
```

## 2. 条目（item）字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | string | 是 | 唯一编号，建议前缀：M 材料 / E 环境 / P 参数 / R 指标 / A 归因 / L 许可证 / D 依赖 |
| `category` | string | 是 | `material / environment / parameter / result / attribution / license / dependency / data / method / other` |
| `question` | string | 否 | 本条要回答的问题 |
| `paper_claim` | string/null | 否 | 论文/材料的原始声明（转述必须可回溯） |
| `evidence.locator` | string/null | 是* | 定位（页码/行号/区块） |
| `evidence.quote` | string/null | 是* | 逐字原文 |
| `evidence.source` | string/null | 否 | `paper / appendix / supplement / code / log / config` |
| `value` | any/null | 否 | 解析后的取值（参数值、指标值、路径、版本等） |
| `provenance` | string | 是 | `paper / appendix / supplement / code_default / code_inferred / self_set / missing` |
| `comparison` | object/null | 否 | 仅数值条目：`{paper_value, observed_value, tolerance, within, abs_diff, rel_diff}` |
| `conflicts` | list | 否 | 冲突来源列表，每项带 locator+quote |
| `status` | string | 是 | 见下 |
| `note` | string/null | 否 | 归因/说明 |

\* `status=reported` 时 `evidence.locator` 与 `evidence.quote` 均为必填，否则 `verify` 判失败。

## 3. status 六态

| 状态 | 含义 | 进入条件 |
|---|---|---|
| `pending` | 待核验 | 初始值，尚未填证据 |
| `reported` | 已确认 | locator+quote 齐备，结论可入 result.json |
| `not_reported` | 论文未报告 | 已穷尽检索原文仍无 |
| `source_conflict` | 来源冲突 | 多来源不一致，全部记录 |
| `extraction_failed` | 提取失败 | 扫描件/乱码/加密无法读取 |
| `human_review` | 需人工 | 容差未声明、口径不可比或数值不可解析 |

## 4. provenance 取值依据

| 取值 | 含义 |
|---|---|
| `paper` | 论文正文明确给出 |
| `appendix` | 附录给出 |
| `supplement` | 补充材料给出 |
| `code_default` | 仓库/代码默认值 |
| `code_inferred` | 从代码逻辑推断 |
| `self_set` | 复现者自行设定（必须声明，不能冒充论文值） |
| `missing` | 未找到，登记为缺口 |

## 5. 台账与 result.json 的关系

- result.json 的每个契约字段值，应对应至少一条 `status=reported` 的台账条目；`not_reported`/`source_conflict` 条目同步进 `uncertainty` 数组。
- 差异归因条目（category=attribution）逐条写进 result.json 的归因字段，并带归因类别与依据。
- `verify` 的校验顺序：契约字段完整 → status 合法 → 台账 reported 项证据完整。任何一步不过，退出码非 0。

## 6. 示例（示意，非正式案例）

```json
{
  "id": "P-01",
  "category": "parameter",
  "question": "学习率是多少？",
  "paper_claim": "learning rate 0.001",
  "evidence": {"locator": "p4.col1.b3", "quote": "we set the learning rate to 0.001", "source": "paper"},
  "value": "0.001",
  "provenance": "paper",
  "comparison": null,
  "conflicts": [],
  "status": "reported",
  "note": null
}
```
