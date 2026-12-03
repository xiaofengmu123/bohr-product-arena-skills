# 契约与 Schema 约定（Conventions）

## 1. 契约优先原则

本 Skill 与「写死字段名」的实现不同：`result.json` 的字段**由 `/input/case.json` 的
`output_contract` 决定**。init 阶段解析契约并生成骨架，merge 阶段逐字段对齐回填。任何未知键
不删、不改名；声明字段缺失时按声明类型回填缺省值，并把「是否回填」记录进 `contract_alignment`。

## 2. output_contract 支持的三种形态

| 形态 | 示例 | 解析规则 |
|-|-|-|
| dict（字段→说明） | `{"deliverable": "稿件路径"}` | 每键一个字段，value 为字符串即说明 |
| dict（字段→spec） | `{"fact_source_map": {"type": "list", "description": "..."}}` | 读取 type/description/required/default |
| list（字段名） | `["deliverable", "fact_source_map"]` | 每项一个字段，type 默认 any |

契约缺省时回退到 `deliverable` / `fact_source_map` / `version_limits` 三个默认字段。类型缺省
回填规则：`list/array` → `[]`，`dict/object/map` → `{}`，其余（string/number/bool/any）→ `null`。

## 3. result.json 顶层结构

```json
{
  "case_id": "来自 case.json 的 id/case_id",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "<output_contract 声明的每个字段>": "对应类型的值，无则回填缺省值",
  "sources": ["claim_id/locator/quote 或 ref_id/locator/citation"],
  "uncertainty": ["marker/status/note"],
  "pending_human": ["需人工确认项"],
  "change_log": ["ts/step/note"],
  "errors": [], "degradations": [], "runtime": {},
  "contract_alignment": ["field/declared_in_contract/backfilled/value_kind"]
}
```

## 4. material_index.json 结构

- `materials[]`：`path` / `name` / `size_bytes` / `kind`（pdf/text/office/image/other）/
  `parse_status`（indexed/needs_parser/unreadable）/ `locator_hint` / 文本类含 `line_count` 与 `preview`。
- `claims[]`：每条 `claim_id` + `locator`（如 `file:materials/exp.md#L12-L15`）+ **逐字 `quote`**
  + `kind`（number/unit/sample_size/figure_caption/citation/conclusion/other）。
- `citations[]`：每条 `ref_id` + `authors`/`year`/`title`/`journal`/`volume`/`pages`/`doi`
  + 来源 `locator` 与逐字 `citation`。
- `conflicts[]` / `gaps[]`：冲突与缺口的说明，各带 `locator`。

## 5. 正文标注与引用格式

- 事实溯源：正文事实后跟 `[S:claim_id]`，claim_id 必须在 `material_index.json` 的 claims 中存在，
  且该条含 locator + 逐字 quote。
- 引用绑定：论断后跟 `[C:key]`，key 必须在 citations 中定义、并在文末参考文献区以
  `[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI` 形式出现；无装饰性引用、无错配。
- 缺失/冲突/待核：用 `[缺失]` / `[冲突待确认]` / `[无法解析]` / `[待核]` / `[待确认]` 显式标注，
  并同步写入 `uncertainty`。

## 6. 状态判定（merge 自动执行）

`complete` 当且仅当：主产物字段（契约首字段或 `deliverable`）非空；evidence 报告无悬空
`[S:]`/`[C:]`、无缺 trace；check 报告无未定义引用。否则保持或降为 `partial`；输入为空保持
`insufficient_evidence`；坏 JSON/缺契约保持 `input_error`。禁止虚标 `complete`。
