# 输出契约与 Schema（Conventions）

本文件定义 `/app/output/result.json` 的字段契约、逐候选判定 schema、locator/quote
规范与状态取值。核心原则：**逐一对齐题面统一输出字段，附加字段不覆盖、不改名题面字段**。

## 1. result.json 顶层字段

| 字段 | 来源 | 语义 |
|-|-|-|
| `case_id` | 题面统一字段 | 固定案例编号，取自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名 |
| `result` | 题面统一字段 | 主结果：逐候选判定清单 `judgments` + `coverage` 覆盖率统计 |
| `evidence` | 题面统一字段 | 每条判定的来源、定位、依据或差异记录（扁平可检索列表） |
| `status` | 题面统一字段 | `complete \| partial \| insufficient_evidence \| input_error \| failed` |
| `uncertainties` | 题面统一字段 | 未报告、冲突、权限、适用边界等不确定项列表 |
| `sources` | 附加 | 从 judgments 的 evidence 去重汇总，每条含 `candidate_id`/`locator`/`quote`/`role` |
| `uncertainty` | 附加 | 不确定项汇总（total/by_type/unresolved_markers/has_open_issues） |
| `pending_human` | 附加 | 无法自动确认、需人工复核项 |
| `change_log` | 附加 | 每次改动的 `ts`/`step`/`note` 留痕 |
| `errors` / `degradations` | 附加 | 输入/脚本错误与降级记录 |
| `runtime` | 附加 | `started_at`/`finished_at`/`seconds` |
| `status_reason` | 附加 | status 的机器可读原因 |

`case_id`、`result`、`evidence`、`status`、`uncertainties` 为题面统一输出字段，语义不得覆盖
题面规定的对照、映射、意见处理或核对表；附加字段仅用于可复核性，不参与主判定。

## 2. result.judgments（主结果）schema

每个 judgment 六项齐全（对应评分 R1—R4）：

```json
{
  "candidate_id": "C01-1",
  "observed_features": "普通语言描述命中的表达特征，如：比较级 + 程度副词",
  "verdict": "应修改",
  "contextual_function": "该处句子承担的论证角色，如：因果限定 / 方法顺序 / 证据边界 / 结论限定",
  "evidence": [
    {"locator": "p3[10:18]", "quote": "值得注意的是", "role": "candidate_text"}
  ],
  "handling_direction": "只说明清什么、保什么；不得给出改写句",
  "protected_information": "应保留的定义、条件、否定范围、方法顺序、证据或结论边界（可 null）"
}
```

- `verdict` 只允许 `应修改` / `应保留` 二选一，脚本强制校验，无第三种状态。
- `observed_features` 用普通语言，不套用命中词清单；形式触发不自动等于应修改。
- `evidence` 至少一条，每条含 `locator` + 逐字 `quote`；`role` 建议为
  `candidate_text`（候选本身）/ `co_text`（相邻句）/ `methodology`（方法说明）/ `terminology`（术语定义）。
- `handling_direction`：对“应修改”说明**只清理的对象**及不可丢失信息；对“应保留”说明
  **必须保护的功能**。全文不出现改写后的句子。

## 3. locator 与 quote 规范

- locator 形如 `p<段落号>[<start>:<end>]`，为段落拼接文本内的字符区间，可回到原稿核对；
  也可使用题面给定锚点（如 `C01-1`、`段3`、`方法第2步`），优先用能定位原文的最小片段。
- quote 必须是材料**原文字串**（含标点），不得改写、不得意译；取不到时写
  `[无法解析]` 或 `[缺失]`，不臆造。证据校验对非占位 quote 做逐字命中检查。
- 相邻句/相邻段作为 `co_text` 依据时，quote 同样逐字，locator 指向对应段落区间。

## 4. status 取值（与实际完成度一致）

| 值 | 含义 | 触发条件（示例） |
|-|-|-|
| `complete` | 全部候选已判定且证据可回溯，检查通过 | evidence+check 均 ok，无缺/无增/无重 |
| `partial` | 部分完成或存在待核项 | 有判定但仍有缺项、冲突或越界待处理 |
| `insufficient_evidence` | 材料不足无法判断 | 无候选清单、无原稿且无法解析 |
| `input_error` | 输入不可解析 | 坏 JSON、坏编码、缺 case.json |
| `failed` | 运行失败 | 脚本崩溃且无法落骨架（罕见） |

`status` 不得虚标 `complete`；只有 evidence/check 全通过且 deliverable 已产出才允许提升。

## 5. uncertainties 条目

```json
{"type": "unreported | conflict | permission | boundary | other",
 "item": "具体不确定内容", "impact": "对哪些判定/字段的影响"}
```

- 结果中出现 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`[待核]` 时，必须同步写入
  `uncertainties`，否则 check 产生 warning。
- 材料冲突并列各方 + 来源，不隐藏；权限/适用边界单独列 type=permission/boundary。

## 6. 重复运行与确定性

同一 `/input` 两次运行必须产出结构一致的结果：候选顺序按输入候选清单保持，脚本不引入随机
（时间戳仅写入 change_log/runtime，不参与判定）。模型判定若存在随机性，必须在 change_log
记录模型版本与随机设置（固定种子时记录种子），并在 `pending_human` 注明一致率未知。
