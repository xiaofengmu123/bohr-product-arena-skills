# 规则与可复用规范（rules.md）

本文件是 `sci-library-organizer` 的可复用规则表，独立于脚本实现，供他人按同规则复现。

## 1. 目录层级

`--hierarchy` 以逗号分隔维度，按给定顺序拼成目录前缀。可用维度：

| 维度 | 取值来源 | 缺失/未知回退 |
|---|---|---|
| `document_type` | 分类结果（见 §4） | `other` |
| `topic` | 主题词表命中（见 §5） | `uncategorized` |
| `year` | 元数据年份 | `unknown` |
| `type` | 文件扩展名 | `bin` |

- 重复文件归入 `_duplicates/`（`library_relpath` 前缀），保留原名，不参与主题目录。
- 各层目录名经 `slugify`：保留 `[A-Za-z0-9_\u4e00-\u9fff-]`，其余替换为 `-`，合并连续 `-`，截断 40 字符。
- 同名冲突（不同内容）自动追加 `-2`、`-3`…，绝不覆盖、绝不删除 `/input` 原文件。

## 2. 命名模板

`--name-template` 支持三档，字段从 `metadata` 取：

| 模板 | 拼接 | 示例 |
|---|---|---|
| `author-year-title`（默认） | `第一作者姓氏-年份-短标题.ext` | `Doe-2024-Deep-Learning-for-Alloy-Design.bib` |
| `year-title` | `年份-短标题.ext` | `2024-Deep-Learning-for-Alloy-Design.bib` |
| `title` | `短标题.ext` | `Deep-Learning-for-Alloy-Design.bib` |

- 作者取第一作者姓氏（`Last, First` 取 `Last`；无逗号取最后一个词）；中文姓名整段保留。
- 短标题 `slugify` 截断 60 字符；缺少字段逐级降级（缺作者→缺年份→缺标题→原始文件名）。
- 特殊字符、超长标题、多语言标题均经 `slugify` 安全化，保留 CJK。

## 3. 字段映射（BibTeX / RIS → metadata）

| metadata 字段 | BibTeX 字段 | RIS 标签 |
|---|---|---|
| `title` | `title` | `TI` |
| `authors` | `author`（按 ` and ` 切分） | `AU`（多值） |
| `year` | `year`（取首个 19xx/20xx） | `PY`（取首个 19xx/20xx） |
| `journal` | `journal` → `booktitle` 兜底 | `JO` → `T2` 兜底 |
| `doi` | `doi` | `DO` |
| `arxiv_id` | `eprint` → `url`（arxiv.org/abs） | `ID`（含 `\d{4}\.\d{4,5}`） |

- BibTeX `@type` → 类型：`article→journal_article`、`inproceedings/conference→conference_paper`、`phdthesis/mastersthesis→thesis`、`dataset→dataset`、`techreport/unpublished→preprint`。
- RIS `TY` → 类型：`JOUR/JFULL→journal_article`、`CONF/CPAPER→conference_paper`、`THES→thesis`、`DATA/DBASE→dataset`、`ELEC/RPRT/UNPB→preprint`。
- PDF/文本正文用正则抽取 DOI（`10.xxxx/…`）、arXiv（`arXiv: 或 arxiv.org/abs/`）、年份，作为补充。

## 4. 文件类型分类（确定性兜底；decisions 可覆盖）

| 扩展名 / 信号 | 类型 |
|---|---|
| PDF 文件名含 supplement/si/appendix | `supplementary_material` |
| PDF 文件名含 preprint/arxiv | `preprint` |
| PDF 文件名含 thesis/dissertation | `thesis` |
| PDF 文件名含 conf/proceedings | `conference_paper` |
| PDF 无文本层 | `scanned_document` |
| csv/tsv/xlsx/json/h5/npy/parquet/zip/sqlite 等 | `dataset` |
| md/txt/tex/ipynb/docx/rtf | `notes` |
| png/jpg/tiff/bmp 等图片 | `scanned_document` |
| BibTeX/RIS `@type`/`TY` | 见 §3（优先级最高） |

优先级：BibTeX/RIS 结构化类型 > decisions > 文件名启发式 > 扩展名规则。

## 5. 标签归一与主题词表

- 主题从文本命中内置词表（machine_learning / computer_vision / NLP / materials_science / chemistry / biology / medicine / physics / energy / environmental_science / mathematics / computer_science），最多取 3 个，按命中数降序、同名字典序稳定排序。
- 标签 = `document_type` 的人类可读形式 + 主题词（空格转下划线前保留语义）。标签去重、粒度受控，避免标签爆炸。
- 模型可通过 `decisions.json` 的 `topics`/`tags` 覆盖，覆盖即采用且按 evidence 记录。

## 6. 去重与版本

- **去重**：SHA-256 字节级分组；组内按相对路径字典序取首个为保留件，其余 `duplicate_of` 指向保留件、`keep=false`。同内容不重复复制。
- **版本聚合**：非重复材料按版本键分组——DOI（归一化）> arXiv（去 `vN` 后缀）> `标题(归一化)+年份`。
- 版本角色：decisions 指定优先；否则按规则——`preprint→preprint`、含 `journal` 字段→`published`、`supplementary_material→supplementary`、其余→`revision`。无法判定写入 `version_role=revision` 并保持可复核。

## 7. evidence_map 与 decisions.json 结构

每字段证据三元组 `{value, basis, locator, quote}`：

```json
{"value": "Deep Learning for Alloy Design",
 "basis": "bibtex", "locator": "bibtex:refs.bib:doe2024:title",
 "quote": "Deep Learning for Alloy Design"}
```

`decisions.json`（模型补充，覆盖脚本启发式；每字段带 locator+quote，缺 quote 降为 low）：

```json
{"schema_version": "1.0.0",
 "entries": [{
   "source": "papers/paper.pdf",
   "document_type": "journal_article",
   "topics": ["materials_science"], "tags": ["alloy design"],
   "metadata": {"title": {"value": "...", "locator": "pdf_text:papers/paper.pdf", "quote": "..."},
                "authors": {"value": ["Doe, J."], "locator": "...", "quote": "..."},
                "year": {"value": 2024, "locator": "...", "quote": "..."},
                "doi": {"value": "...", "locator": "...", "quote": "..."}},
   "version_role": "published", "duplicate_of": null, "keep": true}]}
```

## 8. 依赖与边界

- 仅 Python 3 标准库（≥3.8）；`pdftotext` 仅用于 PDF 文本层，缺失时降级为 `scanned_document`/`has_text_layer=false`。
- 文本读取顺序 `utf-8-sig→utf-8→gbk/big5→latin-1`，单文件 2MB 截断。
- `/input` 只读；整理只复制到 `/app/output/library/`；回滚即删除 `rollback.json` 列出的目标文件。
- 不虚构作者/年份/DOI；缺失写 `not_reported`/`pending_human`；冲突写 `source_conflict`。
