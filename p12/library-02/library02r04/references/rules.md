# 整理规则与字段映射（可复用、可复现）

本文是 `scripts/core_impl.py` 的规则说明。所有规则**确定性**（不依赖随机数），
**只采纳有来源的证据**；没有证据的字段写 `not_reported`，并进 `limitations`/`pending_human`。

## 1. 目录层级（--hierarchy）

| 维度 | 取值 | 缺失时的降级 |
|---|---|---|
| `document_type` | 见 §3 分类枚举 | 固定写 `other`，不猜测 |
| `year` | 4 位年份 | 缺少年份**不建**年份层，写 `limitations` |
| `topic` | decisions.json 中的 `metadata.topic` | 缺失跳过该层 |
| `type` | 与 `document_type` 相同的冗余层 | 缺失写 `other` |

实际目标路径 = `library/<维度值…>/<规范文件名>`。重复内容的目标名带 `-2/-3` 后缀，不覆盖。

## 2. 命名模板（默认 `author_year_title`）

优先级与降级链（缺少字段就跳过，绝不补造）：

1. `第一作者_年份_标题.ext`（三要素齐全）
2. `第一作者_标题.ext`（缺年份）
3. `年份_标题.ext`（缺作者）
4. `标题.ext`（仅有标题）
5. `unnamed.ext`（三要素全缺，进入 `pending_human`）

规则：

- 作者取首作者；`姓, 名` 取逗号前；否则取最后一个空白分词；中文全名原样保留。
- 标题、作者、年份逐段 `sanitize`：去除 `<>:"/\|?*` 与控制字符，空白折叠，
  单段上限 40/60/80 字符，总文件名 ≤ 150 字符。
- 保留原扩展名，不做大小写改写；同目录同名不同内容自动 `-N`。

## 3. 分类枚举与判定顺序（deterministic，先强信号后弱信号）

| document_type | 判定依据 | 置信度 |
|---|---|---|
| `bibliographic_record` | 扩展名 `.bib/.ris/.enl`，或文本头部含 BibTeX/RIS 块 | high |
| `scanned_document` | PDF 且 `has_text_layer=false`（无文本层/加密/扫描件） | high |
| `supplementary` | 文件名含 supplement/supporting information/appendix/si_ | medium |
| `notes` | 文件名或文本含 note/readme/todo/journal/logbook | medium |
| `search_record` | 文件名或文本含 search/query/question | medium |
| `index` | 文件名含 index/catalog/inventory/manifest/registry | medium |
| `thesis` | 文本含 thesis/dissertation | high |
| `preprint` | 文本含 preprint/arxiv/working paper | high |
| `conference_paper` | 文本或文件名含 proceedings/conference/workshop/会议缩写 | medium |
| `dataset` | 扩展名属数据类（csv/tsv/xlsx/zip/h5/npy…） | high |
| `figure` | 扩展名属图像类 | high |
| `journal_article` | PDF 有文本且含 DOI/期刊 | medium |
| `journal_article` | PDF 有文本、无更强信号（默认） | low |
| `other` | 文本/二进制无任何信号 | low |

判定顺序固定：bibliographic → scanned → 文件名类标记 → thesis → preprint →
conference → dataset → figure → pdf 默认 → 其他。每次判定都写 `classification_basis`
与 `classification_confidence`，供 `evidence_map` 核对。

## 4. 元数据字段映射与证据来源

| 字段 | 来源优先级 | 置信度 |
|---|---|---|
| `title` | BibTeX `title` / RIS `TI,T1` > PDF 首行候选 | high / low |
| `authors` | BibTeX `author` / RIS `AU`（`and` 分列） | high |
| `year` | BibTeX `year` / RIS `PY,Y1` > 文本中 `©/(c)/published` 上下文 | high / medium |
| `journal` | BibTeX `journal/booktitle` / RIS `JO,T2,JF` | high |
| `doi` | BibTeX `doi` / RIS `DO` > 文本 `10.xxxx/...` 正则 | high / high |
| `arxiv` | BibTeX `eprint`(type=arxiv) / 文本 `arXiv:ID` | high |
| `keywords` | BibTeX `keywords` / RIS `KW` | medium |

**只采纳上述来源**；作者/年份/DOI 不从 PDF 正文猜测（PDF 无结构化作者行）。
字段无来源 → `not_reported`，并追加 `limitations[code=missing_field]`。

## 5. 去重与版本

- **字节级去重**：SHA-256 完全相同 ⇒ 后出现的（按 relpath 排序）标
  `disposition=duplicate`、`duplicate_of=<保留件 source>`，不复制、不删除。
- **别名**：符号链接 `islink=true` + `symlink_target` 单独记录；内容哈希相同但路径不同
  仍按重复处理，两条路径都保留在 `evidence.hashes` 中。
- **版本组**：组键优先 `doi:`，其次 `arxiv:`，最后 `t:标题|y:年份|a:首作者`（归一化后
  长度 > 20 才聚组，防止模糊标题误并）。组 id `v1..vN` 按键排序确定，组内按 source 排序。
  版本角色默认 `candidate`（除非 decisions 给出依据），**不臆断**「哪份是正式版」。

## 6. 证据映射 schema（evidence_map）

每条 claim 必含：`claim_id / subject / field / value / basis / locator / quote /
method / confidence / verified / note`。

- `locator` 形如 `<source>#<field>`；`quote` 为该字段在原文中的上下文片段；
  找不到片段时 `quote=<value>` 本身（非伪造）。
- `basis` ∈ `bibtex | ris | pdf_text | text | filename | extension | rule | decisions`。
- `confidence` ∈ `high | medium | low`；`verified=true` 仅当 basis=decisions（模型已核）。
- 冲突不隐藏：同一字段两来源不一致时，两条都写并标 `source_conflict`。

## 7. 降级与不确定性（本版侧重点）

`limitations[]` 使用类型化 code：

| code | 含义 |
|---|---|
| `missing_field` | 该字段无来源，写 `not_reported` |
| `no_text_layer` | PDF 无文本层（扫描/加密） |
| `tool_unavailable` | pdftotext 缺失 |
| `encoding_fallback` | 用了 gb18030/latin-1 兜底或截断 |
| `text_truncated` | 超过 2MB 截断 |
| `hash_error / stat_error` | 权限或损坏文件 |

`uncertainty` 汇总：`unclassified_files / missing_fields / low_confidence_files /
no_text_layer_files / unverified_claims / has_source_conflict / pending_human_items`。
`pending_human[]` 列出需要人工补元数据的条目与建议动作，模型运行时据此只做「有证据的增量」。

## 8. 幂等与回滚

- 所有列表按 relpath/字段名排序；哈希与版本组 id 由内容派生；catalog/claims/operations
  **不含时间戳**，同一输入重跑逐字节一致。
- `--apply` 只复制（`copy2` 保留元数据时间），**绝不改 /input**；目标已存在标
  `already_present`，不覆盖。
- `work/rollback.json` 列出本次创建的全部目标文件，删除即可回滚。
