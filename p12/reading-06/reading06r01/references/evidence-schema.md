# evidence_map 细粒度证据规范

本包的核心设计取舍是**证据溯源强化**：每一条结论、参数、指标都必须能回到材料中的逐字片段，证据表比通用阅读 Skill 更细，服务于"参数/代码/指标验算与差异归因"子场景。

## 1. 证据条目最小字段（8 项必需）

| 字段 | 含义 | 取值/示例 |
|---|---|---|
| `claim_id` | 条目唯一标识 | `param-lr-01` |
| `claim` | 结论/参数/指标名称 | `learning_rate` |
| `scope` | 结论类型 | `parameter`/`metric`/`material`/`environment`/`code`/`data`/`license`/`dependency`/`result`/`conclusion`/`method`/`other` |
| `provenance` | 取值依据类别 | 见下节四类来源 |
| `locator` | 材料定位 | `p4.col1.b3`、`repo/config.py#L12`、`log/run.log#L88` |
| `quote` | 逐字原文 | 必须与材料一字不差 |
| `confidence` | 置信度 | `high`/`medium`/`low` |
| `status` | 证据状态 | `reported`/`not_reported`/`source_conflict`/`extraction_failed`/`pending_human` |

`reported` 与 `source_conflict` 状态的条目，`locator` 与 `quote` 必须都非空（verify.py 强制）。

## 2. 数值与对比字段（可选，复现场景建议填写）

| 字段 | 含义 |
|---|---|
| `value` | 复原/实测值 |
| `unit` | 单位 |
| `tolerance` | 事前容差（如 0.005） |
| `paper_value` | 论文声称值 |
| `reproduced_value` | 复现值（可给 `{"method_a": 0.907, "method_b": 0.915}`） |
| `deviation` | 偏差 = |复现值 − 论文值| |
| `within_tolerance` | 是否落在容差内（true/false/null=未比对） |
| `attribution` | 差异归因对象或字符串，见下节 |
| `source_file` / `source_type` / `page` | 来源文件、类型（paper/table/figure/code/log/env/appendix）、页码 |

## 3. 参数来源四类（区分依据，禁止混为一谈）

- `paper_declared`：论文正文/附录明确给出，quote 取自原文。
- `code_inferred`：从仓库代码、配置或训练日志推断，quote 取自对应文件。
- `self_set`：材料未给出、由本工作自行设定，必须在 `attribution` 说明设定理由。
- `not_reported`：既未给出也无法推断，写入 `uncertainty.not_reported`，不填 `value`。

正文、附录与代码默认值冲突时，两者都记录并标 `status=source_conflict`，在 `uncertainty.conflicts` 登记，不静默择一。

## 4. 差异归因四类（讲得清）

- `environment`：依赖版本、硬件/驱动、随机种子、系统设置差异。
- `data`：数据版本、切分、预处理、采样差异。
- `implementation`：算法实现、数值方法、初始化、超参传递差异。
- `paper_underdescribed`：论文描述不足，无法唯一复原。

每条归因同样需要 `locator` + `quote`；无法定位的写入 `pending_human` 并给出接管位置。

## 5. 字段四态（完整性）

对 `output_contract` 的每个字段，最终必须落入四态之一：

- `reported`：有证据支撑，值非空。
- `not_reported`：材料未报告，写入 `uncertainty.not_reported`，字段给 `null`/`[]`。
- `source_conflict`：多来源冲突，两方都记录。
- `extraction_failed`：材料存在但无法可靠提取（扫描件/乱码/图片表格），标 `limitations`。

verify.py 对未落入任一态的字段报 `uncovered_field`。
