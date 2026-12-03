# 字段字典与受控词表

本文件定义 result.json 的字段语义、定位符语法与受控词表。抽取脚本与校验脚本以此为准；他人可据此复用。

## 1. 顶层结构

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `case_id` | string | 是 | 输入案例标识，取自 case.json；取不到写 `unknown` |
| `<契约字段>` | 按契约 | 按契约 | `output_contract` 的每个键原样回填，缺值 `null`/`[]` |
| `status` | string | 是 | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `sources` | array | 是 | 来源元数据，每项见 §2 |
| `uncertainty` | array | 是 | 不确定项，每项 `{"item","reason","impact"}` |
| `pending_human` | array | 是 | 需人工接管项，每项说明缺口与位置 |
| `errors` / `degradations` | array | 是 | 硬错误与降级记录，诚实标注 |
| `change_log` | array | 是 | 每项 `{"ts","step","action","note"}`；`ts` 用预算偏移（T+000s）保证确定性 |
| `runtime` | object | 是 | `{"version","started_at","finished_at"}`；仅墙钟两字段可随运行变化 |

契约缺失时回退标准结构：`assertions`、`evidence_map`、`answer_summary`。

## 2. sources 项（追得回）

```json
{"source_id": "S1", "title": "", "authors": [], "year": null,
 "doi": null, "version": null, "type": "paper|dataset|code|note",
 "file": "相对路径", "note": ""}
```

规则：`source_id/title/authors/year/doi/version` 必须与材料一致，**不虚构**；无法确认的字段写 `null`，在 `note` 说明。同一论文不同版本/来源并存时保留全部并标 `source_conflict`。

## 3. 断言项（拆得细 / 对得上）

```json
{
  "assertion_id": "A0001",
  "text": "单主体+单关系+单客体的原子句",
  "subject": "", "predicate": "", "object": "",
  "scope": "条件/限定/量词（如：在xx队列中，n=120）",
  "relation_type": "见 §5",
  "support_level": "见 §4",
  "confidence": "high|medium|low",
  "source_id": "S1",
  "evidence": {"quote": "逐字原文", "locator": "见 §6",
               "evidence_type": "text|table|figure|formula|metadata"}
}
```

粒度判据：`text` 只能有一个主体、一个关系、一个客体；并列、因果、比较、转折都拆成多条，条件与量词移入 `scope`。比较类断言保留两臂与参照物。

## 4. support_level 受控词表

| 值 | 含义 |
|---|---|
| `direct` | 证据逐字直接支持断言 |
| `inferred` | 由证据间接推论，需在 `scope` 或 `evidence` 注明推理链 |
| `unsupported` | 未找到支撑片段，保留断言并说明 |
| `not_reported` | 原文未报告该事实，不得写成事实 |
| `source_conflict` | 多来源互相矛盾，全部保留 |

## 5. relation_type 受控词表

`asserts`、`reports`、`compares`、`measures`、`causes`、`correlates`、`defines`、`derives`、`identifies`、`evaluates`、`describes`、`predicts`、`invalidates`。映射不下结论时用 `describes` 兜底；禁止自由文本堆砌。

## 6. 定位符语法（读得懂 / 追得回）

`<relpath>#p<page>.par<para>`，例如 `materials/paper.txt#p3.par2`。正则可解析：`^(.*?)#p(\d+)\.par(\d+)$`。文本文件 `page=1`；PDF 按 `\f` 分页、空行分段。每条 evidence 的 `quote` 必须能从该 locator 对应语料行中逐字找到；语料见 `/app/work/evidence_corpus.jsonl`（每行含 `locator/file/page/para/text/char_start/char_end`）。

## 7. 最小充分性判据

`quote` 取「能独立判断该断言真假」的最短连续片段：优先一句话；若断言涉及比较或因果，取包含两臂/因果关系的连续两句；禁止整段粘贴。校验脚本检查 `quote` 非空且 `locator` 存在。
