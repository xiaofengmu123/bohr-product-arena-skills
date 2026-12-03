# 输出契约与 schema（Conventions）

本文件定义语境判别 Skill 的 `result.json` 结构与字段语义。所有字段以 UTF-8 写入，
`json.load` 可读；未知键不改名、不删除，缺值给 `null` 或 `[]`。

## 1. result.json 顶层字段

| 字段 | 类型 | 必需 | 语义 |
|-|-|-|-|
| `case_id` | string | 是 | 固定案例编号：优先取候选前缀 `C01/C02/C03/P01`，回退 `case.json` 的 `id`/`case_id` |
| `result` | array | 是 | 主结果：逐候选判断数组（见第 2 节），是本题评分主入口 |
| `evidence` | object | 是 | 来源、定位、依据或差异记录（见第 3 节） |
| `status` | string | 是 | `complete \| partial \| insufficient_evidence \| input_error \| failed` |
| `uncertainties` | array | 是 | 未报告、冲突、权限和适用边界 |
| `uncertainty` | array | 是 | 与 `uncertainties` 同义的汇总视图（兼容不同读取方） |
| `sources` | array | 是 | 材料来源清单，每项 `{name, path}` |
| `pending_human` | array | 是 | 需人工确认项 |
| `change_log` | array | 是 | 每次改动 `{ts, step, note}` |
| `errors` | array | 是 | 运行错误记录 |
| `degradations` | array | 是 | 降级记录 `{scope, kind, note, file?}` |
| `runtime` | object | 是 | `{started_at, input_dir, output_dir, work_dir}` |

除上表外，`/input/case.json` 的 `output_contract` 全部字段必须原样并入（`init` 自动合并）。

## 2. result[] 元素（逐候选判断）

| 字段 | 类型 | 必需 | 语义 |
|-|-|-|-|
| `candidate_id` | string | 是 | 候选编号，如 `C01-3`、`P01-2`，必须与输入候选清单一致 |
| `observed_features` | string | 是 | 观察到的表达特征（普通语言），如“程度强调”“比较关联限定”“编号堆叠” |
| `verdict` | string | 是 | 严格二选一：`应修改` 或 `应保留`；脚本自动归一 `revise/keep` 等别名 |
| `contextual_function` | string | 是 | 语境功能：承担定义/条件/方法顺序/因果限定/证据边界/纯连接/程度排序等 |
| `evidence` | object | 是 | `{locator, quote, context?}`，见第 3 节 |
| `handling_direction` | string | 是 | 处理方向：应修改→只清理对象+不可丢失信息；应保留→必须保护的功能 |
| `expression` | string | 否 | 候选锚点的逐字原文（方便回看，缺省为 evidence.quote） |
| `confidence` | string | 否 | `high \| medium \| low`，可选 |

**verdict 归一规则**：`revise/modify/修改/change/edit` → `应修改`；`keep/retain/保留/preserve`
→ `应保留`。result.json 落盘时必须是这两个中文值之一。

## 3. evidence 结构

单条判断内：`{ "locator": "第2段第3句", "quote": "…原文逐字…", "context": "相邻句原文" }`。
`quote` 必须是材料原文字串，取不到写 `[无法解析]`，禁止凭文件名或标签补造。

顶层 `evidence` 汇总：`{ "source_files": [...], "candidate_map": {"C01-3": {locator, quote}},
"conflicts": [...] }`，`candidate_map` 按 `candidate_id` 建立候选到依据的映射，便于复核。

## 4. status 语义

- `complete`：全覆盖、无悬空、无越界、无缺字段、result 已产出、依据齐全。
- `partial`：部分候选未判或存在缺口，但产物可用。
- `insufficient_evidence`：材料缺失或无法解析，不足以判断。
- `input_error`：输入为空/坏 JSON/坏编码导致无法解析契约。
- `failed`：运行异常且无可用产物。

`merge` 只会在「全覆盖且无缺口」时把 status 提升为 `complete`，否则保持/回退为 `partial`，
**不得虚标 complete**。

## 5. 最小可核引用格式

证据统一写 `locator + 逐字 quote`；如材料含文献条目，引用格式统一为
`作者. 题目. 期刊 年份;卷(期):页. DOI`，缺失字段写 `unknown`，不杜撰 DOI。
