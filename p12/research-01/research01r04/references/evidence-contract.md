# 证据契约与回源规则

本文定义本 Skill 中"证据"的最小可复核单元，以及结论到材料的回链规则。目标：任何读者拿到 `result.json`、`evidence_map.json` 与 `/input` 材料后，能独立复跑并核实每条结论。

## 1. 证据行的最小字段

`evidence_matrix` 每行必须包含：

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | 是 | 稳定标识 `E1..En`，同一输入两次运行保持一致 |
| `subquestion` | 是 | 指向 `decomposition.md` 中某个子问题 `SQn` |
| `source` | 是 | 材料相对路径（如 `materials/a.pdf`）或绝对路径 |
| `locator.unit_type` | 是 | `page | section | table | para | figure` |
| `locator.unit_id` | 是 | 如 `p3 §2.2`、`Table 2 第3行`、`第2段` |
| `quote` | 是 | 逐字引用，不得改写、不得省略号代替关键数字 |
| `claim` | 是 | 该证据支持的论断（一句） |
| `judgment` | 是 | `supports | partial | unsupported | conflicts | extraction_failed` |
| `reason` | 是 | 为什么该证据支持/不支持论断 |
| `conclusion_ids` | 是 | 回链到结论 `C1..Cn` |

## 2. 回源校验（quote_integrity）

脚本 `main.py selfcheck`（V11）与 `finalize` 生成的 `evidence_map.json` 会对每条 quote 做逐字校验：

- **verified**：归一化（合并空白）后的 quote 逐字出现在解析出的源文本中。
- **failed**：源文本可读但找不到该 quote —— 必须修 quote 或降级结论强度。
- **not_applicable**：源是 PDF 且无同茎 `.txt/.md/.text` 提取件、或源不可定位 —— 记入 `degradations`，结论强度降为 `inferred`。

校验只回答"材料内是否有这段文字"，不判定该文字的科学真伪。

## 3. 结论强度分级

| strength | 使用条件 |
|---|---|
| `established` | 至少 1 条 `supports` 证据 + quote 逐字 verified，且无 `conflicts` 证据 |
| `inferred` | 有 `partial` 证据，或 quote 无法逐字回源但位置可定位 |
| `conjectural` | 仅凭检索缺口推断、方法外推或领域常识，无材料内支持 |

## 4. 冲突证据的处理顺序

1. 两条证据都写入 `evidence_matrix`，`judgment` 分别标 `supports` 与 `conflicts`。
2. 在 `uncertainty.conflicts` 并列 `source_a`、`source_b`、`issue`。
3. 若材料内可裁定（样本量、方法、年份、条件差异），写 `resolution` 及依据；否则 `resolution=undetermined`。
4. 受冲突影响的结论强度降为 `inferred`，不得写"尚存争议"了事。

## 5. 来源登记

`sources` 逐条记录实际使用来源：`{id, path, kind, title, retrieved_at, note}`。只登记确实取回并读过内容的来源；没有 DOI/URL 就写 `not_reported`，不臆造。

## 6. 工具调用记录

每次检索/抓取/解析记录：`{tool, action, params, result_count, error, ts}`，写入 `/app/work/`（可并入 `payload.json` 的 `tool_trace` 字段）。这样结论可回链到"哪一步、用什么参数、返回什么"。
