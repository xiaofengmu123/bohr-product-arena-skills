# 规则与中间表示说明（sci-library-organizer）

本文档是可复用规则表，供 Agent 与评审复现、复核与修改。所有规则均实现在
`scripts/core_impl.py`，不是只写不用的说明文字。

## 1. 五层中间表示（本版核心设计）

一次整理被拆成五层结构化 JSON，每层可独立打开、diff、回滚；字段与状态机如下。

| 层 | 产物路径 | 内容 | 性质 |
|---|---|---|---|
| 事实层 | `/app/work/inventory.json` | 文件/目录/大小/SHA-256/权限/编码/文本层/文本预览 | 纯观测，不判断 |
| 语义层 | `/app/work/decisions.json` | 类型/元数据/标签/版本角色，每条带 locator+quote | 可编辑（模型可覆盖） |
| 操作层 | `/app/output/plan.json` | 复制/去重/归档计划，含版本组与冲突 | 执行前逐条复核 |
| 执行层 | `/app/work/rollback.json` | 实际创建了哪些目标文件 | 删除即回滚 |
| 核对层 | `/app/work/verification.json` | 重扫输出，按 SHA-256 把目标映射回输入 | 闭环审计 |

操作状态机：`planned -> executed -> verified`。脚本在干跑时只生成 `planned`；
`--apply` 后生成 `verified`，并把异常写回 `op.error`，绝不把失败写成成功。

## 2. 目录层级（`--hierarchy`）

维度按 `document_type/topic/year/type/kind` 任意组合（逗号分隔，默认
`document_type`）。取数来源：

- `document_type`/`type`：语义层的 `doc_type`
- `topic`：首个标签（无标签时 `general`）
- `year`：元数据年份（缺失时 `unknown`）
- `kind`：扩展名类别（`pdf`/`bibtex`/`dataset` 等）

未知值统一落 `unknown`，保证目录结构稳定、可比较。层级段一律经 `_sanitize_segment`
清洗（去路径分隔符与控制字符）。

## 3. 文档类型判定（按优先级）

1. `.bib`/`.ris` 文件本身 → `bibliography`
2. 文件名正则强信号：`suppl|supplement|appendix`→`supplementary_material`；
   `thesis|dissertation`→`thesis`；`preprint|arxiv`→`preprint`；
   `conference|proceedings|workshop|iclr|neurips|...`→`conference_paper`；
   `dataset|data.csv|.xlsx|...`→`dataset`；`note|readme|todo`→`notes`
3. PDF 文本前 2000 字符含 `arXiv` → `preprint`（弱）
4. 扩展名兜底：`.pdf`→`journal_article`（低置信 0.4）；
   `.csv/.tsv/.json/.xlsx/.sql`→`dataset`；`.md/.txt/.html`→`notes`；其余→`other`

每条判定都写 `basis`（`filename`/`pdf_text`/`extension`/`bibtex`）+ `locator` + 匹配到的
逐字 `quote`；兜底判定 confidence ≤ 0.4，明确是弱信号。

## 4. 元数据字段映射

| 结果字段 | BibTeX | RIS | PDF 文本 |
|---|---|---|---|
| title | `title` | `TI`/`T1` | 首页首个含 ≥4 词、≥20 字符的非全大写行 |
| authors | `author`（按 `and` 拆分） | `AU`/`A1` | 未从 PDF 抽取（避免误判） |
| year | `year` | `PY`/`Y1` | 首页 `19xx|20xx` 正则 |
| journal | `journal` | `JO`/`JF` | 未从 PDF 抽取 |
| doi | `doi` | `DO` | `10.\d{4,9}/...` 正则 |
| arxiv | `eprint`/`archiveprefix` | — | `arxiv:\d{4}.\d{4,5}v?n` 正则 |

BibTeX 标题匹配：PDF 首页标题与 `.bib` 条目 `title` 做归一化（NFKC、小写、去标点、
去空白）后精确或 ≥60% 包含匹配；命中则整条元数据取自 BibTeX，`basis=bibtex`。

## 5. 命名模板

`{第一作者姓氏}_{年份}_{标题前 9 词}.{扩展名}`，全部经 `_sanitize_segment` 清洗。

降级规则：缺作者则省略作者段；缺年份则省略年份段；缺标题则回退到原文件名主干；
全缺则用原文件名主干，再缺才用 `unknown`。多作者只取第一作者（姓氏）；长标题按
词数截断；特殊字符（`/\:*?"<>|` 与控制符）替换为 `_`；Unicode 保留（NFKC 归一）。

命名冲突：同路径不同 SHA-256 时追加 `-2`/`-3`，绝不覆盖。同路径同 SHA-256 时标
`already_present`，保证幂等。

## 6. 去重与版本

- 字节级去重：同 SHA-256 只保留首个（按相对路径排序），其余 `duplicate_of` 指向首个，
  不创建副本文件。
- 版本组键：优先 `doi`；其次 `arxiv`（去 `vN` 后缀）；再次 `标题|年份|第一作者` 归一化。
- 版本角色：`supplementary`（文件名信号）> `preprint`（arXiv 无 DOI）> `revision`
  （文本含 `revised|revision|vN`）> `publisher_version`（有 DOI）> `undetermined`。
- 所有版本成员均复制保留（绝不删除）；`plan.version_groups` 记录成员与角色，供区分
  正式版/预印本/补充材料/修订版。

## 7. 标签（有界词表 + 同义合并）

`TAG_VOCAB` 约 16 个规范标签（`machine_learning`、`molecular_dynamics`、`dft`、
`catalysis`、`battery`、`genomics`、`protein_structure`、`climate` 等），每个标签对应
正则与基础置信度；每文件最多 5 个，从标题/摘要/文件名命中处取逐字 `quote`。
同义合并与粒度控制见 `TAG_VOCAB`/`TAG_SYNONYMS`（如 `deep learning`→`machine_learning`）。
标签是候选，低置信度或无文本层时进 `pending_human`，不硬塞。

## 8. 证据 schema（evidence_map.claims[]）

每条 claim 必含：`claim_id`、`subject`（相对路径）、`field`、`value`、`basis`、
`locator`、`quote`、`method`、`confidence`、`verified`、`note`。
`quote` 为空时置信度降为 `low`、`verified=false`、`quote="not_reported"`；只对**已确定**
字段生成 claim，未提取字段进 `uncertainty.missing_fields` 与 `pending_human`，绝不编造。
冲突不隐藏：同字段两处来源不一致时两条都记录并标 `source_conflict`（本版脚本对
确定性哈希与规则冲突自动在 `plan.conflicts`/`failures.conflicts` 落账）。

## 9. 决策覆盖机制（先落盘、后精修）

脚本先用强信号生成 `/app/work/decisions.json`；Agent/模型可编辑该文件，再
`--decisions /app/work/decisions.json` 重跑，覆盖启发式字段。decisions.json 条目结构：

```json
{"schema_version":"1.0.0","entries":{
  "<rel_path>":{
    "doc_type":{"value":"journal_article","confidence":0.9,"basis":"bibtex",
                 "locator":"refs.bib","quote":"@article{"},
    "title":{"value":"...","confidence":0.8,"basis":"bibtex","locator":"...","quote":"..."},
    "authors":{"value":["Smith, John"],"...":"..."},
    "year":{...},"journal":{...},"doi":{...},"arxiv":{...},"version_role":{...},
    "tags":[{"value":"catalysis","confidence":0.8,"basis":"keyword_match",
              "locator":"text","quote":"catalyst"}]
  }}}
```

## 10. 边界

- 不做单篇精读、全文翻译、写作润色、文献检索发现。
- 无文本层/OCR 失败只标 `has_text_layer=false`，元数据写 `null`/`not_reported`。
- 只读 `/input`，只写 `/app/output` 与 `/app/work`；整理为复制，不移动、不删除原文件。
