# 字段字典与受控词表

本文件定义 `result.json` 与草稿 `draft_assertions.json` 的字段语义、受控词表、粒度判据与去重/合并规则。抽取时逐条对照；不理解的字段不得臆造，标 `not_reported`。

## 1. result.json 顶层结构

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 输入标识，取自 `case.json`；缺失时写 `unknown` 并在 `errors` 说明 |
| `<output_contract 每个字段>` | 按契约 | **原样回填全部键**，不改名、不删未知键；类型按契约 schema |
| `status` | enum | `ok \| partial \| insufficient_evidence \| input_error` |
| `sources` | array | 来源元数据（去重后），与 `nanopublication.sources` 同步 |
| `uncertainty` | array | 不确定项、缺口、冲突，每条为字符串或对象 |
| `change_log` | array | `{ts, step, action, note}`，留痕每次关键动作 |
| `errors` / `degradations` / `pending_human` | array | 硬错误 / 降级处理 / 需人工接管项 |
| `runtime` | object | skill 名、生成时间、Python 版本 |
| `nanopublication` | object | 标准断言结构（见下），契约字段之外始终附带 |

契约字段缺省时，回退标准结构：顶层 `assertions`、`evidence_map`、`answer_summary`（见 `core_impl.CANONICAL_CONTRACT`）。

## 2. nanopublication 块

```json
{
  "assertions": [ ... ],
  "evidence_map": [ {"assertion_id": "...", "evidence": {...}, "source_id": "..."} ],
  "answer_summary": "人类可读摘要",
  "sources": [ ... ],
  "uncertainty": [ ... ],
  "change_log": [ ... ]
}
```

## 3. 单条断言（assertion）字段

| 字段 | 必填 | 类型 | 说明 |
|---|---|---|---|
| `assertion_id` | 是 | string | 由内容哈希 `A`+sha8(text) 生成，可人工覆写；跨运行稳定 |
| `text` | 是 | string | 单主体+单关系+单客体的原子句 |
| `subject` | 是 | string | 主体（研究单元/基因/蛋白/方法/群体…） |
| `relation` | 是 | string | 关系谓词短语 |
| `object` | 是 | string | 客体（结果/数值/对象/比较臂） |
| `relation_type` | 是 | enum | 受控词表，见 §5 |
| `scope` | 否 | string | 条件/限定/量词/样本/时间窗，复合句拆分后保留在此 |
| `polarity` | 否 | enum | `positive \| negative \| neutral` |
| `evidence` | 是 | object | `{quote, locator, evidence_type, quote_verified?, verify_note?}` |
| `support_level` | 是 | enum | 见 §5 |
| `confidence` | 是 | enum | 见 §5 |
| `source_id` | 否 | string | 指向 `sources[]` 中的 `source_id` |

`evidence` 子字段：`quote`（逐字原文，可含 `…`/`[...]` 省略号）、`locator`（见 §4）、`evidence_type`（见 §5）、`quote_verified`（merge/validate 写入的布尔或 null）、`verify_note`（校验说明）。

## 4. 证据定位（locator）格式

- PDF 段落：`paper.pdf#p3.par2`（第 3 页第 2 段）
- PDF 页：`paper.pdf#p3`
- 文本段落：`materials/paper.txt#par2`
- 整文件：`materials/paper.txt` 或 `paper.pdf`

`locator` 必须真实存在于 `work/evidence_corpus.jsonl`；`validate` 会解析并做逐字校验。找不到的 locator 标 `locator_unresolvable`，不静默通过。

## 5. 受控词表

`relation_type`：`asserts, claims, observes, reports, compares, correlates, causes, inhibits, increases, decreases, expresses, binds, regulates, localizes, quantifies, improves, predicts, derives, refutes, hypothesizes, concludes, other`。

`support_level`：`direct`（证据直接支撑）、`indirect`（需一步推论）、`unsupported`（找不到支撑片段）、`not_reported`（原文未报告）、`conflict`（来源冲突）。

`evidence_type`：`quote, table, figure, formula, supplement, method`。

`confidence`：`high, medium, low, unverifiable`。

`polarity`：`positive, negative, neutral`。

`status`：`ok, partial, insufficient_evidence, input_error`。

## 6. 粒度判据（拆得细）

一条断言只含**一个主体、一个关系、一个客体**：

- 并列句（A、B 和 C 均升高）→ 拆成多条，共用主语或各自补全。
- 因果句（X 上调 Y，从而抑制 Z）→ 拆成 `X 上调 Y` 与 `Y 抑制 Z` 两条，链路关系写入 `scope` 或 `relation`。
- 条件/限定（在…条件下/在…样本中/与…相比）→ 保留到 `scope`，不得并入 `text` 造成复合句。
- 比较类断言保留两臂与参照物，如 `X 相比安慰剂使 B 降低 30%`，主体=X、关系=reduces、客体=B by 30% relative to placebo。

## 7. 证据最小充分性判据（对得上）

- `quote` 是能单独支撑该断言的**最短逐字片段**；整段塞进 `quote` 视为不合格。
- 优先段落级 locator；跨页证据用页级或整文件级，并在 `verify_note` 说明。
- 图表/公式证据：`evidence_type` 用 `figure/table/formula`，`quote` 写图题/表题/公式原文，`locator` 指向所在页/段。
- 间接推论：`support_level=indirect`，`confidence` 下调一档。

## 8. 来源元数据（追得回）

每条来源至少 `source_id, title`；尽量补 `authors, year, doi, version, file, url`。**只写材料中真实出现的信息**，DOI/年份/作者缺失就留 null，禁止编造。`source_id` 由 `S`+hash(title+year) 生成，跨运行稳定；同名来源去重。

## 9. 去重与合并规则

- 断言去重键：规范化后的 `text`（空白折叠、去首尾）。
- 来源去重键：`source_id`。
- 冲突信息不隐藏：同一指标两个来源不一致，两方都记录，`support_level=conflict`，并写入 `uncertainty`。
- 重复 merge 幂等：草稿未提供的键保留既有值（见 `core_impl.merge_draft`）。

## 10. 草稿（draft_assertions.json）结构

Agent 抽取后写 `work/draft_assertions.json`，再运行 `merge`：

```json
{
  "contract_values": {"<契约字段>": "<显式值>"},
  "assertions": [ "<assertion 对象>" ],
  "sources": [ "<source 对象>" ],
  "answer_summary": "string",
  "uncertainty": [ "string 或 object" ],
  "pending_human": [ "string" ]
}
```

`contract_values` 可显式覆盖契约字段；未覆盖的契约字段由 `merge` 按字段语义（含 `assert/sourc/evidence/summar/uncertain` 等词）自动映射，避免契约字段留空。
