# 输出契约与 Schema（conventions.md）

本文件定义语境判别任务的输入发现规则、候选字段、result.json 顶层结构与
判判断项的完整字段。脚本按此结构生成骨架并校验，Agent 按此结构填写。

## 1. 统一外层字段（result.json 顶层）

| 字段 | 类型 | 必需 | 说明 |
|-|-|-|-|
| `case_id` | string | 是 | 来自 `/input/case.json` 的 `id`/`case_id`/`challenge_id`，缺省取输入目录名 |
| `result` | array | 是 | 主结果：逐候选判断列表（见 §2） |
| `evidence` | array | 是 | 证据映射：每项 `{claim_id, source, locator, quote}`，供 R2/R4 复核 |
| `status` | string | 是 | `complete / partial / insufficient_evidence / input_error / failed`，须与实际完成度一致 |
| `uncertainties` | array | 是 | 未报告、冲突、歧义、适用边界；每个候选的 `[待确认]` 等标记必须在此登记 |
| `pending_human` | array | 建议 | 需人工裁定的项（冲突取舍、权限不足、外部信息缺失） |
| `sources` | array | 建议 | 材料与文献条目（名称、路径、解析状态） |
| `change_log` | array | 建议 | 每次改动 `{ts, step, note}`，从 init 到 merge 全程留痕 |
| `errors` / `degradations` | array | 建议 | 运行失败与降级记录，如实填写 |

`output_contract` 若在 case.json 显式定义（对象或数组），其键须**原样全量回填**，
未知键不删不改名，缺值给 `null`/`[]`；未定义时默认上述五类核心字段。

## 2. 逐候选判断项（result[] 元素）

| 字段 | 类型 | 必需 | 说明 |
|-|-|-|-|
| `id` | string | 是 | 候选编号，须与输入清单/高亮锚点一致（如 `C01-1`） |
| `feature` | string | 是 | 观察到的表达特征（普通语言：程度比较、枚举结构、强调语、绝对化等） |
| `verdict` | string | 是 | 仅二选一：`应修改` 或 `应保留`；骨架期为 `PENDING` |
| `function` | string | 是 | 语境功能：该表达在论证中承担什么角色（定义/条件/顺序/证据边界/结论边界/连接等） |
| `evidence` | object | 是 | `{locator, quote}`；`locator` 形如 `P3`（段落）+ 句序，`quote` 为材料逐字片段 |
| `direction` | string | 是 | 处理方向：只清理什么、不可丢失什么；不改写原文、不扩大候选范围 |
| `uncertainty` | string/null | 建议 | 该候选的局部不确定说明；无法二选一时不得硬填，改写进 `uncertainties` |

## 3. 判定口径（二元、不越界）

- `verdict` 只允许 `应修改` / `应保留`；形式命中（脚本圈出）不自动等于应修改。
- 判断对象严格限定在候选锚点及其所在句/相邻上下文；**不改写原文**，**不输出改写稿**，
  **不把候选之外的句子列为处理对象**（越界按 R3 扣分）。
- `direction` 对"应保留"必须说明保护的定义、条件、方法顺序、证据边界或章节功能；
  对"应修改"必须说明只清理的对象与不可丢失信息。

## 4. 证据与溯源

- 每条判断的 `quote` 必须是材料原文字串（脚本已从 Word `.docx` 抽取段落与黄色高亮 span，
  见 `material_index.json` 的 `documents` 与 `candidates`）。
- `quote` 取不到原文时写 `[无法解析]` / `[未定位]`，并写入 `uncertainties`，**不凭文件名或
  领域标签补造内容**。
- `evidence[]` 汇总 `result[]` 的 claim 级证据，供评审回到原稿核对；`claim_id` 与候选 `id` 一致。

## 5. 状态语义

- `complete`：全部候选有二选一判断，无悬空 id、无缺 trace、无缺口、无未登记的不确定标记。
- `partial`：有产出但存在 PENDING / 缺口 / 降级 / 未登记不确定项。
- `insufficient_evidence`：无 Word 材料、无候选清单、材料不可解析等导致无法完成。
- `input_error`：输入目录不存在、case.json 坏 JSON 且无其他可解析材料。
- `failed`：脚本或流程异常，已保留骨架并记录 `errors`。

## 6. 材料定位（locator）

- `.docx` 段落按出现顺序编号为 `P1, P2, …`；句序在段落内用 `/S<k>` 或直接 `P3` 定位。
- `material_index.json` 存 `documents`（全文）供 `evidence` 校验 quote 可回查；
  存 `candidates`（id/anchor/locator/quote/context_before/context_after）供 Agent 阅读上下文。
