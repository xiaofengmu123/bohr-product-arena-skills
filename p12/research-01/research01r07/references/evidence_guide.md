# 证据溯源与结论强度规范

本规范约束"材料事实、合理推断、无法确定"三类表述，与 `evidence_matrix`、`uncertainty`、`research_product.conclusions` 三个字段直接对应。

## 1. 证据条目（evidence_matrix 每行）

必填字段与要求：

| 字段 | 要求 |
|---|---|
| `id` | 稳定且唯一，如 `E1`、`E2`（同一次运行内固定，不因重跑改变） |
| `subquestion` | 命中 `decomposition.md` 中的子问题 id |
| `source` | 相对 `/input` 的路径，如 `materials/a.pdf` |
| `locator` | `{"unit_type": "page|section|table|para", "unit_id": "p3 §2.2"}` |
| `quote` | **逐字引用**，从材料原文复制，不改写、不补字、不省略关键限定词 |
| `claim` | 该证据支持/反对的论断 |
| `judgment` | `supports / partial / unsupported / conflicts / extraction_failed` |
| `reason` | 为什么该证据支持该 claim |
| `conclusion_ids` | 反指回 `research_product.conclusions` |

## 2. 逐字引用规则

- quote 必须能在源文件文本中逐字定位（脚本会做归一化后子串匹配：忽略空白差异，容忍 PDF 列式抽取造成的换行）。
- PDF 文本用 `pdftotext -layout` 抽取后再复制；若原图无文本层，quote 取空并标 `extraction_failed`，不要凭图臆测文字。
- 定位用 `page`（`p3`）、`section`（`§2.2`）、`table`（`Table 2`）、`para`（`para 4`）之一，避免模糊的"文中提到"。

## 3. 结论强度（strength）

| 强度 | 条件 | 示例 |
|---|---|---|
| `established` | 材料明确陈述，且单一来源或高度一致的多来源 | "材料报告 X 有效" |
| `inferred` | 由材料合理推导，但材料未直接陈述 | "可推断 X 适用于相似人群" |
| `conjectural` | 超出材料范围的推测 | 必须同时写入 `undetermined` 或 `pending_human` |

## 4. 冲突证据处理

同一指标两来源不一致时，两个来源都保留，并写：

```json
{"source_a": "materials/a.pdf", "source_b": "materials/b.pdf",
 "issue": "疗效数字不一致", "resolution": "未裁定，并列呈现",
 "evidence_ids": ["E3", "E4"]}
```

禁止静默择一；无法裁定则 `resolution="undetermined"` 并在 `uncertainty.undetermined` 再记一条。

## 5. 研究空白（gaps / pending_human）

必须写"具体缺什么"，例如"缺少 2015 年前数据""缺少安慰剂对照""3 篇摘要无全文，结论待补"。禁止写"需要进一步研究""证据有限"这类套话。前者属于基于检索缺口的空白，后者是凭空判断。

## 6. 失败降级

- PDF 无文本层 → `judgment=extraction_failed`，`pending_human` 建议 OCR。
- 缺 `pdftotext` → `evidence_map` 该条 `quote_integrity=unverifiable`，记入 `limitations`。
- quote 无法回源 → 结论强度降为 `inferred/conjectural`，并记入 `quote_integrity.failed`。

## 7. 可复核要求

`run_trace.jsonl` 逐条记录工具调用（search 的 query、fetch 的 URL、解析的命令与退出状态），使任何结论都能回溯到"哪一步、什么参数、得到什么"。
