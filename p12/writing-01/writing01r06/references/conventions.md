# 中间表示与输出契约（Conventions & Schema）

本 Skill 的核心设计取舍是「先建中间表示，再写稿，后复核」：正文不是一次性生成，而是从
三份结构化中间产物派生，改动在中间表示上可回溯，成稿后自动校验。

## 1. 中间表示（写 /app/work/，全程增量更新）

### 1.1 plan.json —— 写作计划（先于正文）

| 字段 | 类型 | 含义 |
|-|-|-|
| `case_id` | string | 与 result.json 一致 |
| `audience` / `genre` / `format` | string | 受众、体裁、交付格式，来自 case.json |
| `citation_style` | string | 引用格式（如 APA / GB/T 7714），未知写 `unknown` |
| `target_words` | int/null | 字数约束，无则 null |
| `sections[]` | list | 每项 `{id,title,required,status,claims[]}`；status ∈ planned/written/missing |
| `glossary[]` | list | 术语表：`{term,canonical,variants[]}`，统一术语与缩写 |
| `constraints[]` | list | 题目/契约中的硬约束原文或转述 |
| `status` | string | skeleton → planned → done |

写作前必须把 output_contract 与学科模板要求的章节逐条登记为 `required=true`；写到哪节就
把该节 `status` 更新，并把该节使用的 `claim_id` 回填到 `claims[]`，实现章节↔事实双链。

### 1.2 figure_model.json —— 图表模型（结果段与图注的单一事实源）

| 字段 | 类型 | 含义 |
|-|-|-|
| `figures[]` | list | 每项 `{figure_id,label,source_locator,caption,panels[],key_values[],belongs_to_section,status}` |
| `tables[]` | list | 同上结构，字段 `table_id,label,...` |
| `status` | string | skeleton → modeled |

- `key_values[]` 每项 `{name,value,unit,precision,source_claim}`：图表里的每个关键数值、
  单位、误差、显著性标记都要登记，并指回 material_index 的 `claim_id`。
- `caption` 只允许两种来源：材料原图注逐字摘录，或由 `key_values` 推导并标 `[S:claim_id]`；
  图注缺失时 `status=missing_caption`，正文相应描述标 `[缺失]`。
- 不允许凭趋势把相关性写成因果；`status=unparseable` 的图表不进入正文数值。

### 1.3 material_index.json —— 材料索引（所有事实的溯源根）

| 字段 | 类型 | 含义 |
|-|-|-|
| `materials[]` | list | 每项 `{material_id,path,kind,status,claims[],citations[]}` |
| `claims[]` | list | 每项 `{claim_id,statement,locator,quote,type,confidence}` |
| `citations[]` | list | 每项 `{key,authors,year,title,journal,volume,issue,pages,doi,status}` |
| `conflicts[]` / `gaps[]` | list | 口径冲突与材料缺口，逐条记录 |

- `quote` 必须是材料原文字串；解析失败写 `[无法解析]`，不凭文件名或领域标签补造。
- `type` ∈ number/unit/sample_size/significance/caption/conclusion/method/term。
- 文献取不到全文时 `status=metadata_only`，DOI 缺失写 `null`，禁止杜撰。

## 2. result.json 输出契约（写 /app/output/）

顶层键 = `case_id` + **output_contract 全部字段**（缺失值给 null，不改名不删未知键）+
固定附加字段：

| 字段 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 来自 case.json 的 `id`/`case_id`，缺省用文件名 |
| `status` | string | complete / partial / insufficient_evidence / input_error / failed |
| `deliverable` | string | 主稿件相对/绝对路径（如 `manuscript.md`） |
| `fact_source_map` | object | claim_id → {locator, quote, ref_key} 的映射（收口时回填） |
| `version_limits` | object | 修改差异、未确认项、材料缺口 |
| `sources` | list | 每条事实/引用/异常的唯一化来源记录 |
| `uncertainty` | list | 全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` |
| `pending_human` | list | 需要人工确认的决策点 |
| `change_log` | list | 每次改动 `{ts,step,note}` |
| `errors` / `degradations` | list | 运行异常与降级原因 |

`status` 判定规则（merge 自动执行）：无悬空 `[S:]/[C:]`、无缺 locator/quote、章节与图表
检查通过、deliverable 已产出 → `complete`；任一项不满足 → `partial`；材料不足 →
`insufficient_evidence`；坏 JSON → `input_error`。

## 3. 正文标记约定

- 事实来源：`[S:claim_id]`，claim_id 必须在 material_index 存在。
- 引用：`[C:key]`，key 必须在 material_index 的 citations 存在，并在文末参考文献区
  以 `[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI` 最小可核格式定义。
- 待核标记：`[待确认]`、`[缺失]`、`[冲突待确认]`、`[无法解析]`、`[待核]`，必须同步进
  `uncertainty`，不得硬填数值。
