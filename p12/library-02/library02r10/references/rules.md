# 规则与规范（可复用，非硬编码到单一脚本）

本文件是 `sci-library-organizer` 的可复用规则表。脚本 `scripts/core.py` 实现这些规则；修改规则时应同步脚本，避免文档与实现分叉。

## 1. 目录层级（`--hierarchy`）

维度取值：`document_type` / `topic` / `year` / `type`（逗号分隔，可任意组合）。默认 `document_type,topic`。

| 维度 | 取值来源 | 缺失降级 |
|---|---|---|
| `document_type` | 见 §2 词表 | `unknown` |
| `topic` | `facts.json` 的 `topic` | `uncategorized` |
| `year` | 元数据 `year`（严格 `19xx/20xx`） | `undated` |
| `type` | 文件扩展名（去点） | `noext` |

路径段一律经 `sanitize_segment` 清洗：NFKC 归一、移除 `\/:*?"<>|` 与控制字符、空白折叠、去首尾点、限长 96 字符。

## 2. 文献类型词表与分类规则

词表：`journal_article, preprint, conference_paper, thesis, supplement, dataset, scan, note, manuscript, bibliography, presentation, other, unknown`。

机械分类（`classify_document`，强信号；`facts.json.document_type` 可覆盖）：

| 信号 | 类型 |
|---|---|
| `application/pdf` | `pdf`（泛型，待语义证据细化为期刊/预印本等） |
| `.bib` / `.ris` | `bibliography` |
| `.csv`/`.tsv`/`.xls`/`.xlsx` | `dataset` |
| `.json`/`.yaml`/`.yml` | `dataset` |
| `.md`/`.txt`/`.rst`/`.log` | `note` |
| `.tex`/`.doc`/`.docx` | `manuscript` |
| `.ppt`/`.pptx`（或 pptx 媒体类型） | `presentation` |
| `image/*` | `scan` |
| 其余 | `other` |

`pdf` 与 `unknown` 计为「未分类/泛型」，是 status=`partial` 的判据之一；语义细化必须来自 PDF 文本层或 `facts.json` 的逐字证据，不允许凭文件名臆断。

## 3. 自动命名模板

模板：`{第一作者姓氏}-{年份}-{短标题}.{原扩展名}`，三段均缺失时回退到原文件名（清洗后）。

- 姓氏：作者列表第一项；`Last, First` 取逗号前段，否则取末词。
- 年份：仅接受 `19xx/20xx` 四位。
- 短标题：空白折叠后 ≤60 字符；超长按最后一个空格截断并去尾部标点。
- 冲突解决：目标已存在且内容不同 → 追加 `-2`/`-3`/…（见 §5）。

## 4. 标签生成与归一

- 标签只来自 `facts.json.tags` 或元数据 `keywords`；同一概念归一为小写、去首尾空白、合并空白。
- 粒度控制：优先「研究对象 / 方法 / 材料」三类；避免把自由文本短语直接当标签。
- 无证据的标签不生成；标签来源写入对应 claim 的 `basis/locator/quote`。

## 5. 去重与版本区分

**字节级去重**：按 SHA-256 分组，首次出现的记录为 primary（`keep=true`）；其余记录 `duplicate_of=primary`、`keep=false`，apply 阶段不重复复制（内容可寻址，字节完全相同），在 `library.duplicates` 与 `operations` 中记录。绝不删除 `/input` 原件。

**版本聚合**（`version_group`）按优先级取键：

1. 归一化 DOI（去 `https://doi.org/`、`doi:`、小写）；
2. arXiv 编号；
3. 归一化标题 + 年份（标题仅保留 `[0-9a-z]`）；
4. 兜底 `sha256`。

**版本角色**（`version_role`）：`published / preprint / supplement / revision / duplicate / other`；角色必须有依据，缺依据为 `null` 并进 `pending_human`。

## 6. 证据溯源 schema（claims）

每条 claim 必含：`claim_id, field, value, basis, locator, quote, method, confidence, verified`（`note` 可选）。`locator` 与 `quote` 必须非空，否则该 claim 被丢弃并记入 `pending_human`。

`basis` 允许值：`filename / pdf_text / text / bibtex / ris / sha256 / extension / stat / rule / facts_json / sniff`。`quote` 为逐字片段（哈希类为 `sha256:<hex>`，权限类为 `readable=...,writable=...`）。

**冲突不隐藏**：同一字段两个来源不一致时，两条 claim 都保留，并在 `evidence.conflicts` 与 `failures.conflicts` 标 `source_conflict`。

## 7. facts.json 输入 schema（Agent 语义补充）

```json
{
  "schema_version": "2.0.0",
  "entries": [
    {
      "rel_path": "papers/smith2023.pdf",
      "document_type": "journal_article",
      "topic": "file-organization",
      "tags": ["files", "metadata"],
      "metadata": {
        "title": "A Study of Files",
        "authors": ["Smith, Jane", "Doe, John"],
        "year": "2023",
        "journal": "J. Files",
        "doi": "10.1000/xyz123",
        "arxiv": null,
        "venue": null,
        "pages": null,
        "volume": null,
        "keywords": ["metadata"]
      },
      "version": {"group_id": null, "role": "published"},
      "keep": true,
      "claims": [
        {
          "field": "title", "value": "A Study of Files",
          "basis": "pdf_text", "locator": "papers/smith2023.pdf#page1",
          "quote": "A Study of Files", "confidence": "high", "verified": true
        }
      ]
    }
  ]
}
```

规则：`rel_path` 与 `/input` 相对路径一致；每个非空元数据字段应有对应 claim，否则自动合成 `basis=facts_json, confidence=low, verified=false` 的低置信 claim 并记 `pending_human`。

## 8. 字段映射与依赖

元数据字段：`title, authors, year, journal, doi, arxiv, venue, pages, volume, keywords`。来源优先级：`facts.json`（权威）> BibTeX/RIS（文本内解析）> 文件名/文本首行（弱提示，`confidence=low`）。

依赖：仅 Python 3 标准库（≥3.8）。`pdftotext` 用于 PDF 文本层，缺失时如实降级（`has_text_layer=null`、`degradations` 记录），清单与哈希照常产出。

## 9. 边界

不做单篇精读、全文翻译、写作润色、文献检索发现；不生成预写答案；无材料时输出 `insufficient_evidence` 而非示例填充。
