# 输出契约（result.json 字段定义）

`result.json` 是官方 Harness 验收的主产物，全部键必须存在。若 `case.json` 自带 `output_contract`，其键**原样并入**、未知键不删除；缺值统一给 `null`（对象/字符串）或 `[]`（列表）。

## 顶层结构

| 键 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 案例标识，取自 `case.json` 的 `id`/`challenge_id`/`case_id`，缺省取 `task.md` 的 `challenge_id`，再无则用输入指纹（`sha1` 前 12 位） |
| `status` | string | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `problem` | object | 评分维度一“科研问题与插件价值(30)”之“真实困难(15)” |
| `rationale` | object | 同维度“开发理由(15)” |
| `capability` | object | 评分维度二“插件解决问题的能力(30)”之“新增能力(15)” |
| `reliability` | object | 同维度“结果可靠(15)” |
| `usage` | object | 评分维度三“真实使用与科研收益(40)”之“实际使用(20)” |
| `improvement` | object | 同维度“实际改善(20)” |
| `deliverables` | array | 交付物清单，四类：`plugin`、`sample`、`collaborator`、`readme` |
| `sources` | array | 顶层材料来源清单（文件、角色） |
| `uncertainty` | array | 不确定点：`{about, why, level}` |
| `change_log` | array | 变更记录：`{time, action, reason}`（骨架→定稿的增量痕迹） |
| `pending_human` | array | 需人工确认的缺口 |
| `errors` | array | 捕获的异常 |
| `degradations` | array | 降级说明 |
| `runtime` | object | `{started_at, finished_at, seconds}` |

## 维度对象字段

`problem`：`shared_goal`（成员共同研究什么）、`friction_point`（配合在哪一步出问题）、`research_impact`（对研究的影响）、`evidence`（逐字证据数组）。
`rationale`：`existing_tools`（原有共享工具/脚本/Skill）、`dsh_value`（哪项协作操作值得接入 DSH）、`evidence`。
`capability`：`handoff`（一位成员留下的材料/证据/方法）、`reuse`（另一位如何接着使用/核对/补充）、`evidence`。
`reliability`：`attribution`（共同产物及各自贡献可核对）、`reproducibility`（换一份适用材料或修订一次仍走通）、`evidence`。
`usage`：`collaborator_record`（至少一位实际合作者完成的那一步记录/产物）、`evidence`。
`improvement`：`before`（原协作过程）、`after`（改善后过程）、`measured_gain`（减少追问/返工/错用的核实）、`evidence`。

## 证据格式（硬要求）

每条证据：`{"locator": "materials/screen.md#L12", "quote": "逐字原文片段", "claim": "该证据支撑的结论", "note": "可选"}`。`locator` 用 `文件#L行号` 或 `文件#段落标识`；`quote` 必须逐字取自材料，不得改写。同一指标两个来源不一致时，两条都保留并在 `note` 标 `source_conflict`。无法定位来源的结论不得写入，改标 `pending_human` 或 `not_reported`。

## status 判定（finalize 自动计算，可人工覆盖）

1. 无 `case_id` 或未发现输入 → `input_error`
2. 六个维度对象（`problem/rationale/capability/reliability/usage/improvement`）的全部主字段均非空字符串（含诚实的 `not_reported`），且 `deliverables` 非空 → `ok`
3. 至少一个维度已填或有证据 → `partial`
4. 其余 → `insufficient_evidence`

`not_reported` 是合法填写值：当材料无法支撑某维度时如实填写，仍计入“已填”，避免把“已诚实说明缺口”误判为未完成。

## 交付物类型

`plugin`：可在 DSH 安装、启用、运行的 Skill/Agent/工作台规格（本包输出 `plugin_spec.md`）。
`sample`：脱敏样例，供评委复测。
`collaborator`：实际合作者留下的批注、修订记录或共同产物。
`readme`：实测 DSH 版本、依赖、安装调用、交接方式、复测与核对路径。
