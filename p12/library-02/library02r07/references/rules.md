# 规则与字段映射（可复用规范）

本文是 `sci-library-organizer` 的可复用规则表；脚本不把规则硬编码进单个文件，模型与后续维护者都按此对齐。所有「语义判断」字段都以 `decisions.json` 为唯一人工/模型输入，脚本只做确定性的机械回填与校验。

## 1. decisions.json 结构（模型在步骤 4 产出）

```json
{
  "schema_version": "3.0.0",
  "files": {
    "<相对路径 或 sha256>": {
      "document_type": "journal_article",
      "topics": ["machine_learning"],
      "tags": ["graph_neural_network", "material_prediction"],
      "metadata": {
        "title": "...", "authors": ["...", "..."], "year": "2020",
        "journal": "...", "volume": "...", "issue": "...", "pages": "...",
        "doi": "...", "arxiv": "...", "publisher": "..."
      },
      "version_role": "published",
      "version_group": "可留空（自动按 DOI/arXiv/标题聚合）",
      "canonical": true,
      "claims": [
        {"field": "title", "value": "...", "basis": "pdf_text",
         "locator": "file://paper.pdf#page=1", "quote": "逐字原文",
         "method": "manual_read", "confidence": "high"}
      ]
    }
  }
}
```

- 键可用 `相对路径` 或该文件的 `sha256`；两者都允许，脚本优先按相对路径匹配。
- `claims[].quote` 必须是材料里的**逐字片段**；没有片段就留空，脚本会降 `verified=false`、`quote="not_reported"`，绝不补造。
- 脚本会再自动补机械证据（`inventory`/`size_bytes`/`sha256`/`document_type_hint`），因此 decisions 里无需重复这些字段。

## 2. evidence_map.claims 的字段

| 字段 | 含义 | 必填 |
|---|---|---|
| `claim_id` | 稳定递增 id（`c00001`…） | 是 |
| `claim` | `field=value` 的人类可读表述 | 是 |
| `subject` | 所属文件相对路径 | 是 |
| `field` / `value` | 结论字段与取值 | 是 |
| `basis` | 证据来源：`filename`/`pdf_text`/`text`/`bibtex`/`ris`/`sha256`/`stat`/`decisions`/`extension` | 是 |
| `locator` | `file://<相对路径>[#page=N/#line=N]` | 是（非空） |
| `quote` | 逐字原文；无则 `not_reported` | 是（无则降级） |
| `method` | `mechanical`/`model_judgement`/`manual_read`/… | 是 |
| `confidence` | `high/medium/low` | 是 |
| `verified` | 有无逐字证据 | 是 |
| `note` | 补充说明 | 否 |

## 3. 文档类型（扩展名 → 类型，仅由文件本身决定）

`.pdf→pdf`；`.bib/.ris/.enw→bibliography`；`.csv/.tsv/.json/.jsonl/.npz/.npy/.h5/.hdf5/.parquet/.xlsx/.xls/.dat→dataset`；`.md/.markdown/.txt/.notes→note`；`.docx/.doc/.odt→document`；`.pptx→slides`；`.tex→manuscript`；`.zip/.tar/.gz/.7z→archive`；`.png/.jpg/.jpeg/.tif/.tiff/.svg→image`；其余→`unknown`（进 `uncertainty.unclassified`，不臆测主题）。

`decisions.json` 的 `document_type` 可覆盖扩展名推断；主题 `topics` 只能来自决策/原文，脚本绝不按文件名猜主题。

## 4. 目录层级（--hierarchy）

`document_type`、`topic`、`year`、`type` 任意组合。取值规则：`document_type`=类型；`topic`=首个主题（无则 `uncategorized`）；`year`=元数据年份（无则 `unknown`）；`type`=文档类型。每层经 `slugify` 净化（保留字母/数字/CJK/连字符/下划线，长度截断）。

## 5. 命名模板（--name-template）

| 模板 | 规则 | 缺字段降级 |
|---|---|---|
| `author_year_title`（默认） | `一作姓氏_年份_标题Slug` | 依次省略缺失段，最后退回原文件名词干 |
| `title` | `标题Slug` | 退回原文件名词干 |
| `doi` | DOI 的 Slug | 退回标题→原词干 |
| `original` | 原文件名词干（仅净化） | — |

净化规则：NFKC 归一；`\/:*?"<>|` 与控制符替换为 `_`；去尾随空格/点；Windows 保留名（CON/PRN/AUX/NUL/COM1-9/LPT1-9）加 `_` 前缀；整名 ≤180 字符。同名不同内容冲突时加 `-2/-3` 后缀，记录到 `failures.conflicts`，绝不覆盖。

## 6. 去重与版本

- **去重**：字节级 SHA-256。同一哈希的多份文件，路径最小的为 canonical，其余记 `duplicate_of`，`status=duplicate`，不复制到 `library/`，只归档记录（`/input` 原样未动）。
- **版本聚合键**：DOI > arXiv > `normalize_title(标题)|年份|一作姓氏`。
- **版本角色**（按文件名+文本检测，决策可覆盖）：`supplementary`（supp/SI/appendix）> `revised`（v2+/revised/corrected）> `preprint`（preprint/arXiv 且无期刊 DOI）> `accepted`（accepted/postprint/aam）> `published`（有期刊或 DOI）；否则 `unknown`。
- **canonical 偏好**：`published > accepted > revised > preprint > supplementary > unknown`；同级取相对路径最小者，保证确定性。

## 7. BibTeX / RIS 字段映射（仅原文强信号）

BibTeX：`title→title`；`author→authors`（按 ` and ` 拆）；`year→year`；`journal→journal`；`doi→doi`。RIS：`TI→title`；`AU→authors`；`PY→year`；`JO|JF→journal`；`DO→doi`。其余元数据（如会议、学位、补充材料等）须由决策给出。

## 8. 编码与体积阈值

- 编码顺序：`utf-8-sig → utf-8 → gb18030 → big5 → latin-1`（严格解码，首个成功即用）；全部失败才用 `utf-8(replace)` 并记录 `undecodable:replacement_used`。
- 单文本读取上限默认 2MB（`--max-text-mb`），超限截断并记 `truncated`；PDF 文本层抽取上限默认 64MB（`--max-pdf-mb`），超限跳过文本抽取但保留哈希与清单。
- 哈希为流式读取，不受文件体积影响；超大文件仍完整入 catalog。

## 9. 状态判定

`input_error`（输入目录缺失）→ `insufficient_evidence`（输入存在但 0 文件）→ `partial`（存在 skipped/权限错误/无 decisions/未验证 claim/缺字段/未分类/命名冲突中的任一项）→ `ok`（全部文件覆盖且无缺口）。判定是诚实的：任何缺口都不写成 `ok`。
