# 规则与字段映射（sci-library-organizer 可复用规范）

本文档定义 `scripts/main.py` 与 `scripts/core_impl.py` 使用的分类规则、命名模板、
字段映射与证据 schema。所有规则均**可复用、可审计、非硬编码到单一文件**；
模型补充的 `decisions.json` 也遵循此 schema。

## 1. 目录层级

`--hierarchy` 逗号分隔维度，默认 `document_type,topic`。允许 `document_type/topic/year/type` 任意组合。
文件落盘路径 = `output/library/<document_type>/<topic>/<new_name>`（按给定维度拼接）。
未判定类别归入 `unknown/` 目录，扫描件归入 `scan/`，笔记归入 `notes/`。

## 2. 文献类型（document_type）判定

优先级从高到低：

1. `decisions.json` 的 `document_type` 覆盖（模型判断，仍需 evidence）。
2. BibTeX 条目类型映射：`article→journal_article`，`inproceedings/conference/proceedings→conference`，
   `phdthesis/mastersthesis/thesis→thesis`，`misc/dataset/data→dataset`，
   `unpublished/preprint/techreport/online→preprint`，`book/incollection→book`。
3. RIS `TY` 映射：`JOUR/EJOU→journal_article`，`CONF/CPAPER→conference`，`THES→thesis`，
   `DATA/DBASE→dataset`，`RPRT/UNPB/PREP→preprint`。
4. 文件名/文本关键词（`DOCTYPE_HINTS`，按序首个命中）：supplementary、dataset、conference、
   thesis、preprint、journal_article、notes、scan。
5. 兜底：PDF 无文本层→`scan`；PDF 有文本但无信号→`unknown`；其他→`unknown`。

主题（topic）与标签（tags）用受控词表匹配（`TOPIC_KEYWORDS`、`TAG_VOCAB`，见 `core_impl.py`），
命中词串写入 claim 的 `quote` 作为依据；多主题并列高分→`multidisciplinary`，无命中→`unknown`。

## 3. 命名模板

模板：`第一作者姓氏-年份-标题slug.扩展名`。降级规则：

- 无作者 → `anon`；无年份 → `n.d.`；无标题 → `unnamed`。
- 作者取 BibTeX/RIS 第一位作者；`Last, First` 取逗号前，`First Last` 取末词，
  排除 `van/von/de/la` 等虚词。
- 标题 slug：`&`→`and`，非字母数字/CJK 字符→空格→连字符，多连字符合并，截断 90 字符。
- 同名不同内容 → `-2/-3` 后缀，绝不覆盖；同名同内容 → `already_present`。

## 4. 去重与版本区分

- **字节级去重**：SHA-256 相同 → 后者 `duplicate_of` 指向字典序首个 canonical，记入 `failures.duplicates`。
- **版本分组键**（优先级）：DOI（小写）→ arXiv id（小写）→ 标题（去非字母数字后小写）。
  组内 ≥2 成员才建组。
- **版本角色**：`venue_type=journal_article→version_of_record`；`preprint→preprint`；
  `dataset→dataset`；有 DOI 无期刊→`published_doi`；否则 `unknown`（不臆测）。
  notes 中声明的版本关系（`version: v2 is final of v1` 等）作为 `version_notes` 证据记录。

## 5. 字段映射（结构化元数据 → 统一 metadata）

| 统一字段 | BibTeX | RIS | 其他来源 |
|---|---|---|---|
| title | `title` | `TI`/`T1` | PDF 首行（仅 PDF，低置信） |
| authors | `author`（按 ` and ` 切分） | `AU` 列表 | 无（写 `[]`） |
| year | `year` | `PY` | PDF 前 2000 字符内 `(19|20)\d{2}` |
| journal | `journal`/`booktitle` | `JO`/`JF`/`T2` | 无 |
| doi | `doi`/`url` 内 `10.\d{4,9}/...` | `DO`/`UR` 内 | PDF 文本内 DOI 正则 |
| arxiv | `eprint`/`url` 内 `arXiv:xxxx.xxxxx` | `UR` 内 | PDF 文本内 arXiv 正则 |
| keywords | `keywords` | `KW` | 无 |

PDF 文本层抽取（DOI/arXiv/年份/标题）仅对 `category=="pdf"` 生效，文本/笔记文件不臆测标题。
所有字段缺失 → `null`，写入 claim 时 `quote="not_reported"`。

## 6. decisions.json schema（模型语义判断，可选）

```json
{
  "files": {
    "<input相对路径>": {
      "title": "…", "authors": ["…"], "year": "…", "journal": "…",
      "doi": "…", "arxiv": "…", "venue_type": "…", "keywords": "…",
      "document_type": "…", "topic": "…", "tags": ["…"], "version_role": "…"
    }
  }
}
```

也接受 `{"decisions": {<path>: {...}}}` 形式。每条语义判断应附带可核验的
`locator + quote`（可放入 `evidence` 字段），否则脚本在 `pending_human` 标注。

## 7. 证据 claim schema

每条 claim：`claim_id | claim | subject | field | value | basis | locator | quote | method | confidence | verified | note`。

- `basis` 只允许：`filename / pdf_text / text / bibtex / ris / sha256 / decisions / rule / extension / stat / none`。
- `quote` 为空 → 强制 `confidence=low`、`verified=false`、`quote="not_reported"`。
- 文件系统事实（size/sha256/permissions）`quote`=实测值；语义字段 `quote`=原文逐字片段。
- 冲突：同字段两来源不一致 → 两条都记录 + `evidence.conflicts` 标 `source_conflict`。

## 8. notes 解析（问题 / 别名 / 版本说明 / 期望文件）

对 `.md/.txt`（排除 `task.md`）逐行 best-effort 解析：

- **问题**：`Q1:`、`问题 1:`、`Question 1:` 前缀，或以 `?` 结尾的行 → `library.questions`，
  按类型作答：版本类→版本组；重复类→去重组；计数类→文件数；其他→全文检索 top 片段。
  每条回答带 `evidence`（locator+quote）与 `confidence`。
- **别名**：`alias:`、`aka:`、`also known as:`、`别名:` 或 `A -> B`/`A => B`/`A → B` → 记入 `operations`。
- **版本说明**：含 `version/vN/final/正式版/最终版/supersede/revision` 的行 → `version_notes` claim。
- **期望文件清单**：`files:`/`expected:`/`manifest:`/`index:`/`inventory:`/`文件清单:` 段落下
  的列表项 → 与实盘核对：存在→`index_match`；按 basename 找到→`recoveries`；均无→`missing_references`。
