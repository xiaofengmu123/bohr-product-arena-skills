# 整理规则与数据结构（可复用）

本文件是可独立复用/复核的规则说明，与 `scripts/core_impl.py` 中实现保持一致。任何
改动须同时更新代码中对应常量，避免文档与实现漂移。

## 1. 目录层级（--hierarchy）

默认 `document_type,topic`，可用逗号组合任意维度：`document_type / topic / year / type`。
- `document_type`：文献类型（见 §4 分类规则）。
- `topic`：主题（受控标签首个 facet 的细分名，缺失为 `general`）。
- `year`：年份（缺失为 `unknown`）。
- `type`：扩展名（去点，如 `pdf`、`bib`）。

目录名用 `slugify`（NFKC 归一、非单词字符转 `_`、限制 40 字符）处理后拼接，禁止
出现路径分隔符，保证跨平台可用。

## 2. 命名模板（--name-template）

| 模板 | 组成 | 缺失降级 |
|---|---|---|
| `author_year_title` | `第一作者姓_年份_标题.扩展名` | 姓→`anonymous`；年份→`nd`；标题→原文件主名 |
| `author_year_title_doi` | 上者末尾追加 DOI 后缀 | 无 DOI 时同左 |

- 第一作者姓：逗号格式取逗号前（`Smith, John`→`Smith`），否则取最后一个 token。
- 标题 `slugify` 截断 60 字符；DOI 后缀取 `10.xxxx/` 之后部分截断 30 字符。
- 同名冲突以 `-2`、`-3` 确定性后缀解决，绝不覆盖；同内容目标标 `already_present`。

## 3. 受控标签词表（TAG_VOCAB）

标签形如 `facet:value`，仅当关键词在原文逐字命中才输出并附 `quote`。默认三 facet：
`object`（研究对象）、`method`（方法）、`material`（材料），共约 18 类标签，见
`core_impl.py:TAG_VOCAB`。颗粒度控制：每 facet 最多 6 条，避免标签爆炸；同义合并
与上下位关系通过 facet 前缀表达，未命中不臆测。

## 4. 分类规则（document_type）

优先级：内容信号 > 扩展名默认。
- 内容信号（逐字命中才生效）：`preprint`、`thesis`、`conference_paper`、
  `supplementary`、`erratum`。
- 扩展名：`.bib/.ris/.enl`→`bibliography`；`.csv/.tsv/.xlsx/.xls/.json/.yaml`→`dataset`；
  `.md/.txt`→`note`；`.docx/.tex`→`manuscript`；图片→`scan`；`.zip/.tar`→`archive`；
  `.pdf` 无内容信号时→`journal_article`（低置信，无文本层如实标注）。
- 无法归类→`unknown`，进入 `failures.skipped` 与 `uncertainty.unclassified`。

## 5. 元数据字段映射

| 字段 | 来源（按优先级） |
|---|---|
| `title` | BibTeX `title` → RIS `TI` → PDF 首段 → 文件名（低置信） |
| `authors` | BibTeX `author`（按 `and` 拆分）→ RIS `AU`；PDF 文本不自动提取 |
| `year` | BibTeX `year` → RIS `PY` → 文本首个 1900–2099 年份 |
| `journal` | BibTeX `journal` → RIS `JO/JF` |
| `doi` | 正则 `10.xxxx/…`（文本/BibTeX/RIS） |
| `arxiv` | `arXiv: XXXX.XXXXX` 或 `arxiv.org/abs/…` |

所有字段带 `basis`（来源）+ `locator`（相对路径）+ 逐字 `quote`；缺失写
`not_reported` 或 `null`，绝不补造。

## 6. 去重与版本区分

- **字节级重复**：SHA-256 完全一致 → 组内 relpath 最短者为保留件，其余
  `duplicate_of` 指向保留件，写入 `failures.duplicates`。
- **版本聚合**：DOI、arXiv、归一化标题+年份 任一锚点把 ≥2 个不同文件聚到一起时
  形成 `versions` 组，记录 `anchor_type/anchor/members`。
- **版本角色**：`published`（有期刊的正式论文）> `preprint` > `supplementary` >
  其他类型；角色需有字段证据，未判定为 `unknown`，写进 `pending_human`。

## 7. 证据映射（evidence_map）

每条结论是一条 `claim`：`claim_id`（subject|field|value 的 SHA-256 前 16 位）、
`claim/subject/field/value/basis/locator/quote/method/confidence/verified/note`。
- `quote` 为空 → `confidence=low`、`verified=false`、`quote="not_reported"`。
- 冲突不隐藏：同一字段两处来源不一致时两条都记录，并标 `source_conflict`。
- `library.catalog[relpath].claims` 保存该文件相关 `claim_id`，形成「条目↔证据」双向链。

## 8. decisions.json（模型可覆盖脚本启发式）

```json
{
  "schema_version": "2.1.0",
  "hierarchy": ["document_type", "topic", "year"],
  "name_template": "author_year_title",
  "files": {
    "<relpath>": {
      "document_type": "conference_paper",
      "topic": "ml",
      "tags": [{"tag": "object:ml", "quote": "deep learning"}],
      "title": "…", "authors": ["…"], "year": "2023",
      "journal": "…", "doi": "…", "arxiv": "…",
      "version_role": "published", "duplicate_of": null, "keep": true
    }
  }
}
```

字段值可以是纯值，也可以是 `{"value","basis","locator","quote","confidence","verified"}`
证据对象。模型只覆盖其提供的字段；未提供的字段沿用脚本启发式。无证据的纯值
`quote="not_reported"`、`confidence=low`，绝不当事实使用。

## 9. 失败场景 → 字段映射

| 场景 | 写入 |
|---|---|
| 不可读文件 / stat 失败 | `failures.permission_errors` + `errors` |
| 坏编码（替换字符/截断） | 条目 `encoding/truncated` + `degradations` |
| 加密 PDF / 扫描件无文本层 | `has_text_layer=false` + `failures.skipped` |
| 缺 pdftotext | `degradations`，保留清单与哈希 |
| 同名不同版本 | `failures.conflicts` + 操作日志 `-N` 后缀 |
| decisions 无证据 | `pending_human`，`confidence=low` |

## 10. 幂等与可回滚

- 只复制不移动、不覆盖；`--apply` 才写 `/app/output/library/`，`/input` 原样不动。
- `work/rollback.json` 列出本次创建文件（相对 `output/library` 路径），删除即可回滚。
- 同一输入重复运行，除 `runtime`/`change_log[].ts/seq` 外逐字节一致（排序键 +
  确定性顺序 + 稳定 claim_id）。
