# 输入输出契约与降级矩阵

本文件是 `SKILL.md` 中契约的展开说明，供 Agent 在运行时核对字段语义。

## 1. 输入识别

- 必读：`/input/case.json`、`/input/task.md`。
- 材料扫描：`/input/` 与 `/input/materials/` 下 `.csv`、`.tsv`、`.json`、`.md`、`.txt`。
- `case.json` 顶层键不确定，按“先发现、再假设”读取；`output_contract` 若存在，其键须原样回填进 `result.json`（缺值 `null`/`[]`，不改名、不删键）。

### 场景 A 记录列名（大小写不敏感）

- 编号：`record_id / id / ref / pmid / doi / 文献编号 / 序号`
- 判断：`decision / verdict / include / label / 判断 / 决定 / 结论`
- 理由：`reason / note / rationale / comment / 理由 / 备注 / 批注`
- 成员：`screener / reviewer / member / 成员 / 评审人 / 筛选人`

判断归一化：`include / in / keep / yes / 1 / 留 / 保留 / 纳入` → `include`；`exclude / out / reject / no / 0 / 剔除 / 排除` → `exclude`；`discuss / maybe / uncertain / ? / 讨论 / 待定 / 不确定` → `discuss`。

### 场景 B 记录列名

- 配图：`panel / figure / fig / 图 / 配图 / 小图`
- 原图：`source / source_image / original / image / 原图 / 原始图像`
- 裁剪：`crop / crop_region / region / bbox / roi / 裁剪区域 / 区域`
- 备注：`note / comment / 说明 / 备注 / 批注`

## 2. result.json 字段

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| `case_id` | string | 来自 `case.json` 的 `case_id`/`id`，缺失用输入目录名或 `unknown` |
| `status` | enum | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `scenario` | enum | `literature_reconciliation` / `figure_verification` / `unknown` |
| `summary` | object | 计数结论；场景 A 含 `total_records / unique_ids / agreed / single / disagreements` |
| `artifacts` | list[string] | 相对 `/app/output/` 的产物路径 |
| `evidence_map` | list[object] | 每项 `claim + locator + quote`，quote 为材料逐字片段 |
| `sources` | list[object] | 读到的输入文件、角色、记录数 |
| `uncertainty` | list[string] | 有依据的歧义/缺口 |
| `change_log` | list[string] | 本次运行关键操作（增量改动） |
| `errors` | list[string] | 影响结果完整性的错误 |
| `degradations` | list[string] | 已降级处理的坏文件/坏编码/超限 |
| `pending_human` | list[string] | 需人工决定项 |
| `runtime` | object | 运行秒数与 Python 版本 |

## 3. 状态判定

| 情形 | status |
| --- | --- |
| 有双方记录且合并完成 | `ok` |
| 只有一方记录或部分配图缺标注 | `partial` |
| 无任何可识别交接材料 | `insufficient_evidence` |
| 关键文件损坏且无法产出任何结论 | `input_error` |

## 4. 降级矩阵

| 异常 | 处理 |
| --- | --- |
| 空输入目录 | 退出码 0，`insufficient_evidence` |
| 坏 JSON / 坏编码 | 记录 `degradations`，继续处理其余文件 |
| 单文件 >2MB | 跳过并记录 |
| 写盘失败 | 捕获后写最小合法 `result.json`，不崩溃 |
| 无 Python | 记 `input_error` 到 `errors` |

## 5. 禁止事项

不虚构 DOI、数值、引用或最终决定；缺失写 `not_reported`；同一条目来源冲突时两方都记录并标 `source_conflict`。
