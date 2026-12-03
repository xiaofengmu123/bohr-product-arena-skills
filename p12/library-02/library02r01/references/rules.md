# sci-library-organizer v2.1.0 — 规则与证据模式

本文件是 SKILL.md 的补充规范，描述可复用的规则与数据结构。脚本按此实现；他人可用
`references/checklist.md` 验收，或用 `scripts/selftest.py` 自动化验证。

---

## 1. 目录层级（`--hierarchy`）

默认 `document_type,topic`。可组合的维度：

| 维度 | 取值来源 | 示例 |
|---|---|---|
| `document_type` | 文件类型 + 文本/BibTeX 判定 | `journal_article`、`preprint`、`conference_paper`、`thesis`、`supplement`、`dataset`、`scan`、`notes`、`slides`、`reference`、`other` |
| `topic` | 主题词表命中（见 §3） | `materials`、`biology`、`computer_science` 等；未命中为 `general` |
| `year` | BibTeX/RIS/文本/文件名中的四位年份 | `2023`；缺失为 `yyyy` |
| `type` | 扩展名归一的文件类型 | `pdf`、`bibtex`、`json`、`csv`… |

每个维度段经 `slugify`（NFKC 归一、非法字符转 `_`、长度上限 48、空值 `uncategorized`）。

## 2. 命名模板

`{first_author_surname}_{year}_{slugified_title}.{ext}`

- `first_author_surname`：BibTeX/RIS 作者取首作者；`Last, First` 取 `Last`；否则取末词。
- 缺作者 → `unknown`；缺年份 → `yyyy`；缺标题 → 文件名去扩展名；标题 `slugify` 上限 64。
- 特殊字符（`/` `\` `:` 空格等）统一替换为 `_`；多语言标题保留 Unicode（含 CJK）。
- 同名不同内容 → 自动 `-2`、`-3` 后缀，绝不覆盖；同内容 → `already_present`。

## 3. 标签与主题归一

- 主题来自 `TOPIC_LEXICON` 词表（16 个上位主题），匹配顺序按首次命中位置；命中词写入
  claim.quote 作为依据，未命中为 `general`（confidence=low）。
- 标签来自方法与对象词表（`deep learning`、`simulation`、`experiment`、`review`、`dft`、
  `meta-analysis`、`clinical trial` 等）；只加不重（同义合并），不生成自由长尾词，避免标签爆炸。
- 同义词不做臆测映射：不同写法按原文保留，靠 evidence 溯源而非静默替换。

## 4. 哈希去重与版本聚合

- 去重：`sha256` 完全相等 → `duplicate_of` 指向该组的首个文件，其他标 `status=duplicate`；
  复制只发生一次，重复件只记录不重复复制，保留原文件。
- 版本键：优先级 `DOI(归一化)` > `arXiv ID(归一化)` > `slugified_title::year`。
- 版本角色：组内存在「DOI + journal_article/conference_paper/reference/thesis」者判为
  `canonical`；`preprint` 类型 → `preprint`；`supplement` 类型 → `supplement`；其余 → `revision`。
- 所有文件都保留，不删除、不覆盖；`lineage` 记录 `duplicate_of` / `{role}_of` 边。

## 5. 元数据抽取规则

- BibTeX（`.bib`）：`@type{key, field={...}}`，字段 `title/author/year/journal/booktitle/
  school/doi/eprint/archiveprefix/url/note`；作者按 ` and ` 拆分。
- RIS（`.ris`）：`TY/TI/T1/AU/A1/PY/Y1/JO/JF/T2/PB/DO/M3/UR/SN`；`ER` 结束记录。
- JSON（`.json`）：广度优先查找 `title/authors/year/journal/doi/arxiv` 常见键名。
- PDF：`pdftotext -enc UTF-8` 抽文本层；正则提取 DOI（`10.\d{4,9}/...`）与 arXiv ID。
- 缺失字段一律 `null` 或 `not_reported`，绝不虚构作者/年份/DOI。

## 6. 证据溯源模式（schema_version 2.1.0）

每条结论先落成 `evidence_map.claims[]` 的一条 claim，再反向挂到
`catalog[source].claims`，形成「条目 ↔ 证据」双向链。

### 6.1 claim 字段

| 字段 | 含义 |
|---|---|
| `claim_id` | `c-<source_key前8位>-<序号>` |
| `claim` | 结论陈述（`field = value`） |
| `subject` | `{kind, id(=sha256), path}` |
| `field` / `value` | 判定字段与取值 |
| `basis` | 使用的证据来源列表 |
| `method` | 产生结论的规则/模型（`rule:...` / `model:decision`） |
| `evidence_type` | `filename/pdf_text/text/bibtex/ris/json/sha256/decisions/rule/extension/file_stat` 之一 |
| `locator` | 非空定位串（格式见 §6.3） |
| `quote` | 逐字引用；不可得时写 `"not_reported"`，且 `confidence=low`、`verified=false` |
| `span` | 可选偏移区间 |
| `source_key` | 证据来源的 sha256 |
| `confidence` | `high/medium/low` |
| `verified` | 是否可核验 |
| `contradicted_by` / `resolution` | 冲突链与裁决 |
| `note` / `timestamp` | 备注与时间戳 |

### 6.2 索引层

- `by_subject`：`{sha256: [claim_id...]}`；`by_field`：`{field: [claim_id...]}`。
- `conflicts`：`{claim_ids, field, type, resolution}`，冲突不隐藏，两处都记录。
- `lineage`：`{from, to, relation, basis_claim_id}`，承载重复/版本关系边。
- `rules_applied`：`{rule_id, subject, inputs, outputs, note}`，记录规则级推理轨迹。

### 6.3 locator 约定

- 文本文件：`<relpath>#L<行号>` 或 `#title`、`#year`、`#doi` 等字段锚点。
- PDF：`<relpath>#sha256:<hash>:page:<n>`（有文本层时）。
- 哈希结论：`<relpath>#sha256:<hash>`。
- 模型决策：`decisions.json#/entries/<i>/fields/<field>`。

## 7. decisions.json（模型语义判断入口）

```json
{
  "schema_version": "2.1.0",
  "entries": [
    {
      "path": "relative/path",
      "sha256": "可选，二选一即可定位",
      "fields": {
        "document_type": {"value": "journal_article", "locator": "...",
                          "quote": "逐字引用", "method": "model:decision",
                          "confidence": "high", "note": "..."}
      }
    }
  ]
}
```

规则：`locator` 与 `quote` 缺一则该字段不采纳并进 `pending_human`；采纳的决策覆盖规则判定，
旧 claim 标 `contradicted_by`，新 claim 记 `resolution`。

## 8. 依赖与边界

- 仅 Python 3 标准库（≥3.8）；PDF 文本层依赖 `pdftotext`（缺失时降级，不阻塞清单/哈希/整理）。
- 不修改 `/input`；整理只复制到 `/app/output/library/`；`rollback.json` 列出本次创建文件。
- 单文件文本上限 2MB，超限截断并记录 `truncated`。
- 确定性：所有遍历与排序稳定，无随机源，无网络访问，无隐式时间依赖（时间戳只进
  `runtime`/`change_log`/claim 的 `timestamp`，不进幂等对比范围）。
