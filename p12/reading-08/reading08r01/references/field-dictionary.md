# 字段字典与规则

本文件定义 result.json 的字段、受控词表、定位方案、ID 方案与抽取规则。所有字段名与脚本 `main.py` 的实现保持一致，可直接复用。

## 1. result.json 顶层结构

```json
{
  "case_id": "平台案例标识，原样取自 case.json",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]",
  "answer_summary": "人类可读摘要（字符串）",
  "assertions": ["原子断言数组"],
  "evidence_map": ["证据记录数组"],
  "sources": ["来源元数据数组"],
  "uncertainty": ["不确定项与缺口"],
  "pending_human": ["需人工接管项"],
  "status": "ok | partial | insufficient_evidence | input_error",
  "change_log": [{"ts": "...", "step": "...", "action": "...", "note": "..."}],
  "errors": [], "degradations": [], "runtime": {...}
}
```

契约字段（output_contract）原样回填全部键，不改名、不删未知键；与保留键重名时保留键优先。契约缺失时回退 `assertions` / `evidence_map` / `answer_summary` 标准结构，并在 `degradations` 注明 `output_contract_missing`。

## 2. 断言（assertions[]）字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `assertion_id` | string | 确定性 ID，前缀 `A-`；缺省由 `validate --fix` 用 `sha256(text|subject|relation_type|object|scope)` 回填 |
| `text` | string | 单主体+单关系+单客体的原子句；条件/限定不放正文 |
| `subject` | string | 主体名称 |
| `subject_type` | string | 主体类型（见第 5 节实体类型） |
| `predicate` | string | 关系方向词（自然语言方向，如 "抑制"） |
| `relation_type` | string | 受控关系词（见第 4 节） |
| `object` | string | 客体名称 |
| `object_type` | string | 客体类型 |
| `scope` | string[] | 条件/限定/量词（物种、剂量、样本量、时间窗等） |
| `polarity` | string | `positive`（肯定）/ `negative`（否定） |
| `evidence_ids` | string[] | 支撑该断言的证据记录 ID |
| `support_level` | string | 见第 4 节 |
| `confidence` | number | 0–1；只与证据强度一致 |
| `confidence_basis` | string | 置信度依据（为何是这个值） |
| `source_ids` | string[] | 来源记录 ID |
| `qa_flags` | string[] | 质检标记（见第 6 节） |

## 3. 证据（evidence_map[]）字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `evidence_id` | string | 确定性 ID，前缀 `E-`；`sha256(source_id|norm(quote))` 回填 |
| `assertion_ids` | string[] | 反向引用：该证据支撑的断言 |
| `source_id` | string | 来源记录 ID |
| `quote` | string | 逐字引用原文（连续片段；跨段用省略号并保持顺序） |
| `quote_sha256` | string | `sha256(norm(quote))`，用于防篡改复核 |
| `locator` | string | 见第 7 节定位方案 |
| `char_offsets` | [int,int] | 引文在段落文本内的起止字符偏移 |
| `evidence_type` | string | 见第 4 节 |
| `support_role` | string | `primary`（直接支撑）/ `corroborating`（佐证）/ `context`（背景） |
| `minimal_sufficient` | bool | 是否为最小充分片段 |
| `minimality_note` | string | 最小性判据说明 |

## 4. 受控词表

**relation_type（断言关系）**：
`causes, increases, decreases, inhibits, activates, regulates, correlates, part_of, has_part, is_a, has_property, located_in, expresses, binds, interacts_with, improves, outperforms, compares, agrees_with, contradicts, measures, states`

**support_level（证据强度）**：
- `direct`：证据逐字直接陈述该断言。
- `indirect`：证据经一步推断可推出该断言。
- `inferred`：多步推断或综合多条证据。
- `corroborated`：多条独立证据一致支撑。
- `unsupported`：未找到支撑片段（保留断言并说明）。
- `not_reported`：材料未报告该项（不等于为假）。

**evidence_type**：`direct_quote, table_cell, figure, formula, data_point, cross_ref`

**subject_type / object_type（实体类型，建议）**：
`gene, protein, compound, drug, disease, phenotype, organism, cell_type, pathway, method, metric, dataset, model, claim`

## 5. 断言拆解规则（拆得细）

1. 每个断言只含一个主体、一个关系、一个客体；并列、因果、转折句必须拆分。
2. 条件、剂量、物种、样本量、时间窗等限定移入 `scope`，不混入正文。
3. 比较类断言保留两臂与参照物，关系用 `compares` / `improves` / `outperforms`。
4. 否定句用 `polarity=negative`，不要把否定写进关系方向。
5. 数值断言保留单位与显著性（如 "p=0.03"），置信度按证据强度下调而非删除数值。

## 6. 质检标记（qa_flags）

`over_broad_assertion`（断言过宽）、`missing_subject`（主体混淆/缺失）、`insufficient_evidence`（证据不足）、`relation_direction_uncertain`（关系方向不确定）、`source_missing`（来源缺失）、`subject_ambiguous`（主体歧义）、`unit_unreported`（单位未报告）。标记须能复现：在 `uncertainty` 中给出判定依据。

## 7. 定位方案（locator）

- 文本材料：`<relpath>#par<N>`，N 为段落序号。
- PDF：`<relpath>#p<页>.par<段>`；页由 pdftotext 换页符切分，段按空行切分。
- `char_offsets` 为引文在段文本（空白折叠后）中的起止偏移，由 `lookup`/`validate` 计算。
- 引文必须真实存在于材料；`validate` 用规范化子串匹配核验，失败标 `quote_not_found`，不静默放行。

## 8. 来源元数据（sources[]）

| 字段 | 说明 |
|---|---|
| `source_id` | 确定性 ID，前缀 `S-`；`sha256(file|file_sha256)` |
| `file` | 相对输入根路径 |
| `file_sha256` | 文件内容哈希（追得回的防篡改锚点） |
| `title/authors/year/doi/venue/version` | 文献元数据；只写材料中真实出现的值，缺则 `null` |
| `extraction` | `native_text:*` / `pdftotext` / `failed:*` |
| `locator_scheme` | `page.paragraph` / `paragraph` / `unavailable` |

不虚构 DOI、作者、年份、版本；来源冲突时两条都保留并标 `source_conflict`。

## 9. 去重与合并规则

- 以 `assertion_id` 为键去重（同 text+主体+关系+客体+scope 视为同一断言）。
- 同一断言多条证据：`support_role` 区分 primary/corroborating，`support_level=corroborated`。
- 冲突证据并存，写入 `uncertainty` 并标 `source_conflict`，不静默择一。
- 合并后把「合并/去重」动作写入 `change_log`。

## 10. 确定性约定

- 所有 ID、哈希、偏移由脚本按内容确定性生成；同输入两次运行结果一致。
- `change_log.ts` 与 `runtime` 是唯一允许随运行时间变化的部分。
- 禁止随机采样；抽取顺序按段落序稳定排列。

## 11. 自检清单（对应评分维度）

交付前与每次案例运行后逐条核对；未勾选即缺陷，须修复或在 `degradations`/`uncertainty` 中如实标注。可用 `python3 -B scripts/selftest.py` 自动验证脚本级硬性项。

- [ ] 实际效果：断言为原子句（单主体+单关系+单客体），复合句已拆分，`scope` 保留条件/限定。
- [ ] 实际效果：每条断言内联 `evidence` 有逐字 `quote`，`validate --fix` 后回填 `locator`+`char_offsets` 且无 `quote_not_found`。
- [ ] 实际效果：`support_level`/`confidence` 与证据强度一致，`not_reported` 未写成事实。
- [ ] 实际效果：来源元数据真实（title/authors/year/doi/version），无虚构；result.json 合法且含 `case_id`+契约字段+`status/sources/uncertainty/change_log`。
- [ ] 使用增益：断言数与证据定位数明显多于整段塞字段；`index`+`lookup` 免去人工回原文定位；同输入两次运行 ID 一致。
- [ ] 创新增益：关系/支持/证据类型用受控词表；`quote_sha256`/`file_sha256`/`char_offsets` 构成逐字可复核溯源链；去重合并已执行并留痕。
- [ ] 可靠体验：`--help` 退出码 0；`discover→skeleton→index→lookup→validate --fix` 全链路可跑通；空目录、坏 JSON、缺契约、PDF 无文本层各有合法降级产物且进程不崩溃。
- [ ] 生态贡献：SKILL.md 写清用途/输入输出/流程/异常；本字典、`examples.md`、脚本齐备可复用；示意输出标注「示例」。

最终硬性门槛：`/app/output/result.json` 存在、可 `json.load`、含 `case_id` 与 `status`；未编造任何数值、DOI、引用、运行分数或缺失的软件状态；前 3 分钟已落盘 partial 骨架。
