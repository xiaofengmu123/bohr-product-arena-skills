# 字段字典与受控词表

本字典定义本 Skill 的 Nanopublication 标准结构、字段语义与受控词表。当 `case.json` 的 `output_contract` 缺失或未约定断言结构时，采用此标准结构作为回退；契约中已约定的字段原样回填，二者并存、不互相覆盖。

## 1. 顶层 result.json

| 字段 | 类型 | 语义 |
|---|---|---|
| `case_id` | string | 输入案例标识，取自 case.json；缺失时回退 `"unknown"` 并记录 degradation |
| `status` | enum | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `<契约字段…>` | 按契约 | `output_contract` 的每个字段原样回填：数组→`[]`、对象→`{}`、其他→`null`；不改名、不删未知键 |
| `assertions` | array | 原子断言列表（标准结构主产物；契约同名字段被复用） |
| `sources` | array | 来源元数据，去重后保存 |
| `uncertainty` | array | 不确定项与缺口，含未逐字核验、间接推论、未报告项 |
| `pending_human` | array | 需人工接管的位置 |
| `errors` / `degradations` | array | 硬错误 / 降级记录 |
| `runtime` | object | 预算元信息：900s、64 请求、16384 token |
| `change_log` | array | `{ts, step, action, note}` 时间序留痕，保证可复现 |

## 2. 断言（assertion）结构

每条断言必须是「单主体 + 单关系 + 单对象」的原子句，条件/限定保留在 `scope`，复合句已拆分。

| 字段 | 类型 | 必需 | 说明 |
|---|---|---|---|
| `assertion_id` | string | 否（脚本自动生成） | 内容哈希 `A-<8hex>`，保证重复运行确定性 |
| `text` | string | 是 | 原子断言的完整陈述句 |
| `subject` | string | 是 | 主体（实体/方法/系统） |
| `relation_type` | enum | 是 | 关系类型，见受控词表 |
| `object` | string | 是 | 客体/取值 |
| `scope` | string | 否 | 条件、限定、量词、样本范围（如 "held-out samples", "in vitro"） |
| `polarity` | enum | 否 | `positive` / `negative` / `unknown` |
| `modality` | enum | 否 | `fact` / `hypothesis` / `recommendation` / `unknown` |
| `evidence` | object | 是 | 见证据结构 |
| `support_level` | enum | 是 | 证据支撑强度，见受控词表 |
| `confidence` | number | 否 | 0.0–1.0；必须与 `support_level` 一致 |
| `confidence_basis` | string | 否 | 置信依据（如 verbatim_quote / single_study / meta_analysis） |
| `source` | string | 否 | 指向 `sources[].source_id` |
| `conflicts` | array | 否 | 冲突来源列表 |

### 粒度判据（拆得细）

- 一个断言只含一个可判断真假的命题；含「并且 / 然而 / 因此 / A 比 B 高且 C」的复合句必须拆分。
- 比较类断言保留两臂与参照物：主体=「A」，对象=「B」，`scope` 记量纲与方向（如 "A 比 B 高 12%"，主体 A、关系 quantitative、对象 B，scope 含 "12% 更高"）。
- 因果类断言拆成「因」与「果」两条，分别验证，避免把机制与结果混装。

## 3. 证据（evidence）结构

| 字段 | 类型 | 必需 | 说明 |
|---|---|---|---|
| `quote` | string | 是 | 逐字引用原文片段，不得改写 |
| `locator` | string | 是 | 回到原文的位置，见定位规则 |
| `evidence_type` | enum | 是 | 见受控词表 |
| `verified` | bool | 脚本回填 | quote 是否逐字命中 locator 所指片段 |
| `span` | [int,int] | 脚本回填 | 原文中的字符区间；未命中为 null |
| `match_mode` | enum | 脚本回填 | `verbatim` / `normalized` / `missing_locator` / `not_found` |
| `locator_resolved_by_scan` | bool | 脚本回填 | 跨语料兜底扫描后补定位 |

### 最小充分性判据（对得上）

- quote 应为「恰好支撑该断言」的最短片段，不含无关前后文；允许保留必要的指代与限定。
- 直接证据优先；间接推论标 `evidence_type=inference` 且 `support_level` 相应下调。

### 定位规则（追得回）

- 文本类：`文件名#par<段号>`，如 `paper.txt#par3`。
- PDF：`文件名#p<页>.par<段>`，如 `paper.pdf#p2.par3`。
- 图表/公式/表格：locator 仍指向所在段，`evidence_type` 标 `figure`/`table`/`equation` 并在 quote 中写明图号或表号。
- locator 必须真实存在（由 `scripts/main.py index` 生成的 `work/evidence_corpus.jsonl` 保证）。

## 4. 受控词表（不得自由堆砌）

- `relation_type`：`causal`（因果）、`correlation`（相关）、`comparison`（比较）、`definition`（定义）、`quantitative`（定量值）、`qualitative`（定性）、`attribution`（归属/声称）、`other`。
- `support_level`：`fully_supported`（逐字直接证据）、`partially_supported`（证据只支撑部分）、`indirect`（间接推论）、`unsupported`（找不到支撑）、`not_reported`（材料未报告）、`source_conflict`（来源冲突）。
- `evidence_type`：`direct_quote`、`paraphrase`、`figure`、`table`、`equation`、`cross_reference`、`inference`。
- `status`：`ok`、`partial`、`insufficient_evidence`、`input_error`。

## 5. 来源（source）结构

| 字段 | 类型 | 说明 |
|---|---|---|
| `source_id` | string | 断言引用用的短标识（如 S1），去重键之一 |
| `title` | string | 材料真实标题 |
| `authors` | array | 作者列表 |
| `year` | number | 发表年份 |
| `doi` | string/null | DOI；未报告给 null，不编造 |
| `version` | string | 版本（arXiv vX 等），未知给 null |
| `file` | string | 输入材料相对路径 |
| `type` | enum | `paper` / `dataset` / `supplementary` / `other` |

铁律：来源元数据必须与材料一致；只写材料中实际出现的元数据，缺失写 `null` 或 `not_reported`。

## 6. 去重与合并规则

- 去重键 = `norm(text) | norm(subject) | norm(relation_type) | norm(object)`；相同键只保留首条。
- 同 source_id 来源去重；同 title+year 视为同源，元数据冲突时保留先出现者并记 `degradations`。
- 冲突信息不隐藏：同一指标两个来源不一致，两条断言都保留，`support_level=source_conflict`，`conflicts` 列来源。
