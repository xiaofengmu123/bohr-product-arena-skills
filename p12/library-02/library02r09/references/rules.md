# 规则与可复用资产（sci-library-organizer）

本文件是可被他人复用/迁移的规则表，脚本只读其中的约定、不硬编码到单一文件。
所有结论的证据字段统一遵循 §5 的 evidence claim schema。

## 1. 目录层级（--hierarchy）

可选维度：`document_type`、`topic`、`year`、`type`（逗号分隔，默认 `document_type`）。
示例：`--hierarchy document_type,topic,year` → `journal_article/example-topic/2020/`。

- 缺值降级：`document_type` → `unknown`；`topic` → `uncategorized`；`year` → `undated`；`type` → 文件类型。
- 每段经 `sanitize_segment`：替换非法字符、折叠空白、截断 80 字符；绝不把 `planned` 写成 `copied`。

## 2. document_type 受控词表

`journal_article | preprint | conference_paper | thesis | book | book_chapter | review | dataset | supplementary | report | notes | bibliography | scanned | document | code | archive | manuscript | unknown`

decisions 中给出的值若不在词表内，降级为 `unknown` 并进 `uncertainty.unclassified`。

## 3. 命名模板

`FirstAuthor-Year-ShortTitle.ext`，如 `Smith-2020-A deterministic library organizer.pdf`。

- 第一作者姓氏：`"Smith, Jane"` → `Smith`；`"Jane Smith"` → `Smith`；中文保留原文。
- 缺作者 → `unknown`；缺年份 → `nd`；缺标题 → `sha256[:10]`。
- 特殊字符 → `_`；标题截断 60 字符；全名 ≤120 字符；同名冲突 → `-2`/`-3` 后缀，不覆盖。

## 4. 去重与版本

- **字节级去重**：SHA-256 相同 → 首份为保留件，其余 `duplicate_of` 指向保留件（归档不复制）。
- **版本聚合**（去重后）：DOI 相同 → 同组；否则 arXiv id 相同 → 同组；否则
  归一化标题 + 年份 + 第一作者姓氏 相同 → 同组。
- **版本角色**：有期刊无 arXiv → `published`；有 arXiv 无期刊 → `preprint`；
  其余 → `revision`（进 `pending_human`，不臆测正式/预印本）。
- 归一化标题：NFKC + 小写 + 折叠空白标点（`normalize_title`）。

## 5. Evidence claim schema（每条结论的硬格式）

```json
{
  "claim_id": "c0001",
  "claim": "title is ...",
  "subject": "rel/path",
  "field": "metadata.title",
  "value": "...",
  "basis": "pdf_text|text|bibtex|ris|filename|extension|sha256|stat|rule|decisions",
  "locator": "rel/path or refs.bib::entryKey",
  "quote": "逐字原文片段/哈希/文件名/stat 值",
  "method": "regex|hash|stat|text-extraction|agent-extracted|...",
  "confidence": "high|medium|low",
  "verified": true,
  "note": ""
}
```

**硬规则**：`quote` 必须是真实来源的逐字片段；为空或等于占位符的 claim **不创建**，
对应字段写 `not_reported`/`null` 并进 `uncertainty` 或 `pending_human`。同一
`subject+field` 出现两个不同 `value` 时，两处都保留并标 `source_conflict`。

## 6. 字段映射

| 来源字段 | 元数据键 | 优先级 |
|---|---|---|
| decisions.claims[].value | title/authors/year/journal/doi/arxiv_id/keywords | 最高 |
| BibTeX `title/author/year/journal/doi/eprint` | 同上（`eprint`→`arxiv_id`） | 中 |
| RIS `TI/AU/PY/JO/JF/DO` | 同上 | 中 |
| 文件名中的年份/arXiv/DOI（正则） | year/arxiv_id/doi | 最低（仅强信号） |

## 7. 标签归一

- 标签全小写、去重、排序、单段（无 `/` 或标点）；同义合并见 `synonym_map`（可扩展）。
- 粒度控制：优先「研究对象 / 方法 / 材料」三类，避免标签爆炸；上位词与下位词
  并列表记，不自动合并。
- 默认 `synonym_map` 为空；Agent 在 decisions 里给出的标签若需要同义合并，
  在 decisions 中显式写归一后标签即可。

## 8. 失败场景 → 字段映射

| 场景 | 写入 | status |
|---|---|---|
| 不可读文件/stat 失败 | `failures.permission_errors` + `errors` | partial |
| 坏编码（替换字符） | 条目 `text_errors` + `degradations` | partial |
| 无文本层扫描件/加密 PDF | `has_text_layer=false` + `failures.skipped` | partial |
| 缺 pdftotext | `degradations`，保留清单与哈希 | partial |
| 同名不同版本 | `failures.conflicts` + `operations` 后缀日志 | 不误删 |
| decisions 无证据 | `pending_human`，该字段不采纳 | partial |
| 空输入 | `insufficient_evidence` | insufficient_evidence |
| 缺输入目录 | `input_error` | input_error |

## 9. 自检清单（逐条勾选）

- [ ] `--help` 退出码 0。
- [ ] 空输入 → `insufficient_evidence`；缺输入 → `input_error`；均退出码 0。
- [ ] 坏 `case.json` → `degradations`，契约回退默认，不崩溃。
- [ ] 同一输入连跑两次，`catalog`/`evidence_map`/`operations`（除时间戳）逐字节一致。
- [ ] `--apply` 再跑 `--apply`：同内容目标 `already_present`，不重复复制、不覆盖。
- [ ] `result.json` 合法，含 `case_id` + 契约全字段 + `status/sources/uncertainty/change_log`。
- [ ] `library.catalog` 覆盖每个材料文件；六类要素逐一交代。
- [ ] 每条 claim 的 `locator` 与 `quote` 非空且非占位符；哈希与 `evidence.hashes` 一致。
- [ ] 无证据元数据写 `not_reported`/`null`，不凭空补作者/年份/DOI。
- [ ] 整理前后对照可复核：`/input` 原样未动；`rollback.json` 列出本次创建文件。
