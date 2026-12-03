# 输入/输出契约与降级规则

## 输入契约（运行时）

| 项 | 位置 | 说明 |
| --- | --- | --- |
| 案例 | `/input/case.json` | 研究者案例；若含 `output_contract` 键，其全部字段必须原样回填 |
| 题干 | `/input/task.md` | 任务说明；同名 `task.txt` / `readme.md` 也识别 |
| 材料 | `/input/` 其余文件 | 任意文件名，按 `utf-8-sig -> utf-8 -> latin-1` 容错读取 |
| 工作目录 | `/app/work` | 临时文件；缺省可写 |

识别规则：按文件名（不区分大小写）判定 `case.json` 与题干文件；其余文件一律视为材料。
单文件超过 2MB 跳过并记入 `errors`。坏 JSON / 坏编码记入 `errors` 或 `degradations`，不中断。

## 输出契约（运行时）

主产物写入 `/app/output/`，必需文件：

- `result.json`（必需）：至少含 `case_id`、`status`、`sources`、`uncertainty`、`change_log`；
  题目 `output_contract` 的字段**原样回填**在顶层（缺值给 `null`/`[]`，不改名、不删未知键）。
- `plugin_design.md`：插件设计正文，推理段由 Agent 填充。
- `evidence_map.json`：证据 → 评分维度映射。

### result.json 顶层字段

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `case_id` | string | 案例标识（优先取 case.json 显式 id） |
| `status` | enum | `ok \| partial \| insufficient_evidence \| input_error` |
| 契约字段 | 各类型 | `plugin_files` / `sample_artifact` / `actual_result` / `readme`（或题目自定义） |
| `sources` | array | 每条 `{locator, quote, source, kind}`，逐字摘录 |
| `uncertainty` | array | 不确定性与缺口 |
| `change_log` | array | 每次落盘/改动的 `{time, action, reason}` |
| `errors` / `degradations` / `pending_human` | array | 异常、降级、待人工项 |
| `evaluation` | object | 按六个评分维度组织 `{summary, evidence[]}` |
| `runtime` | object | `{start, end, elapsed_seconds}` |

### status 判定

| 值 | 条件 |
| --- | --- |
| `ok` | 案例已发现、设计无占位残留、契约字段已填、无致命错误 |
| `partial` | 产物已落盘但仍有 `TODO`/待填字段 |
| `insufficient_evidence` | 输入目录为空或缺少 case.json / 材料 |
| `input_error` | 输入目录不存在、不可读，或写盘失败 |

`finalize` 按产物实际内容重新定级，不信任 Agent 声称。

## 证据溯源规则

- 每项证据为 `locator`（如 `materials/paper.md#p3`）+ `quote`（逐字摘录，≤240 字符）。
- 冲突信息不隐藏：同一指标两处不一致时并列记录并标 `source_conflict`。
- 不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 降级策略

1. 缺软件：只用 Python 标准库，无第三方依赖，不会缺包。
2. 缺数据：如实写 `insufficient_evidence` 并列出缺口，不编造章节或数值。
3. 坏编码/坏 JSON：降级读取或跳过，记入 `degradations`，继续处理其余材料。
4. 写盘失败：降到最小合法 `result.json`（`{case_id, status:input_error, errors}`），不让进程崩溃。
5. 重复运行：确定性执行（固定排序、无随机），同一输入两次运行结果一致。
