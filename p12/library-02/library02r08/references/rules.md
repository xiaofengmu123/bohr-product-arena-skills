# 整理规则与字段映射（可复用）

本文档是可独立复用的规则来源；脚本不硬编码本文档之外的领域假设。所有规则产出都可指回 `evidence_map.claims` 的 `locator + quote`。

## 1. 目录层级（`--hierarchy`）

维度顺序即目录层级顺序，支持 `document_type` / `topic` / `year` / `type` 任意组合，逗号分隔，默认 `document_type,topic`。

- `document_type`：文献形态（见 §3）。
- `topic`：主题来源优先级 = decisions.topic > BibTeX `keywords` 首项 > 输入目录名（剔除 `materials/input/files/data/papers/docs` 等通用名）；无证据 → `unclassified`，计入 `uncertainty`。
- `year`：四位年份；缺失 → `unknown`。
- `type`：等价 `document_type` 别名。

路径组件统一 `sanitize_component`：NFKC 归一、替换 `\ / : * ? " < > |` 与控制字符为 `_`、折叠空白、去首尾点划线、单段截 40 字符。层级目录不包含原始文件名，避免泄露旧命名歧义。

## 2. 自动命名模板

默认 `首作者-年份-标题` + 原扩展名，规则：

- 首作者：`Last, First` 取逗号前；西文取末单词作姓；中文整串保留。多作者仅取第一作者（避免文件名过长）。
- 年份：四位数字；缺失则省略该段。
- 标题：NFKC 归一、非法字符转 `_`、空白折叠、单段截 60 字符、去首尾点划线。
- 全字段缺失降级为 `document_type.ext`；更极端时用 `sha256` 前 8 位兜底。
- 同名不同内容：确定性按遍历序追加 `-2`、`-3`……，不覆盖；冲突写入 `operations` 与 `evidence_map`（`name_conflict` claim）。

特殊字符、超长标题、多语言（CJK/西文）与缺失字段均由上述规则处理；模板可替换但需同步改 `build_normalized_name` 与本文档。

## 3. 文献类型分类（优先级从高到低）

1. 管理文件：`case.json/task.md/challenge.json/resources.yaml` 等 → `task_artifact`。
2. `.bib/.ris/.enl/.nbib` → `bibliography`；图像扩展（`.jpg/.png/.tif` 等）→ `scanned_document`。
3. PDF 无文本层 → `scanned_document`（`has_text_layer=false`）。
4. 文件名/文本命中：`supplement|supplementary|supporting information|SI` → `supplementary_material`；`thesis|dissertation|博士|硕士|学位论文` → `thesis`；`preprint|arxiv|预印本` → `preprint`；`conference|proceedings|workshop|neurips|icml|iclr|cvpr|acl|emnlp|kdd|sigir…` → `conference_paper`。
5. 数据扩展名（`.csv/.tsv/.xlsx/.json/.zip/.npz/.h5…`）且路径/内容含 `data|dataset` → `dataset`。
6. 幻灯片扩展 → `presentation`；`.md/.txt/.rst/.tex/.log` → `notes`。
7. PDF 默认 → `journal_article`（置信度 `low`，note 记 `assumed_journal_article`）；其余 → `other`。

每条分类均以 `claim` 记录 `basis∈{filename,extension,pdf_text,decisions,rule}` 与命中片段。

## 4. 元数据字段映射（只取证据）

| 目标字段 | 来源优先级 | 方法 | 证据 basis |
|---|---|---|---|
| title | decisions > BibTeX `title` > RIS `TI/T1` > PDF 首行标题 | 正则/首行启发式 | bibtex/ris/pdf_text/filename |
| authors | decisions > BibTeX `author`(按 ` and ` 拆) > RIS `AU`(按换行拆) | 解析 | bibtex/ris/decisions |
| year | decisions > BibTeX `year` > RIS `PY/Y1` > PDF 正文/文件名 `(19\|20)\d{2}` | 正则 | bibtex/ris/pdf_text/filename |
| journal | decisions > BibTeX `journal` > RIS `JO/JF/T2` > PDF 期刊模式 | 模式匹配 | bibtex/ris/pdf_text |
| doi | decisions > BibTeX `doi` > RIS `DO` > 文本/文件名 `10.\d{4,9}/…` | 正则 | bibtex/ris/pdf_text/filename |
| arxiv | decisions > BibTeX `eprint` > 文本 `arXiv:\d{4}.\d{4,5}(v\d+)?` | 正则 | bibtex/pdf_text/filename |

缺失字段一律 `null`；不得用「猜测值」填充。`decisions` 中带 `_evidence.<field>.quote` 的字段按 `fact` 采纳，否则按 `inference`（`confidence=low`）采纳并进 `pending_human`。

## 5. 去重与版本区分

**哈希去重**：SHA-256 内容寻址，完全相同 → 后出现者 `duplicate_of` 指向首现者，`version.role=duplicate`，不复制、不删除。组信息写 `failures.duplicates`。

**版本聚合键**（`version_key`）优先级：`doi:` > `arxiv:` > `title:首作者/年/归一化标题前80`。无键不聚合。

**版本角色**（`version_role_signals`，按优先级）：

1. `supplement`：含 supplement/supporting information/SI/补充材料。
2. `preprint`：有 arXiv 且无 DOI，或含 preprint/预印本且无 DOI。
3. `revised`：含 revised/revision/vN/final/accepted/author-version/postprint。
4. `published`：有 DOI 或期刊。
5. `candidate_canonical`：其余，note 注明「需人工确认」。

组内 canonical 优先选 `published`，其次 `candidate_canonical`；正式版与预印本并存时正式版为 canonical，预印本标 `preprint`（`version_of` 指向 canonical）。规则只标注、不删除。

## 6. 标签生成与归一

标签只来自证据，避免标签爆炸：

- BibTeX `keywords` / RIS `KW`（按 `;`/`,`/` and ` 拆）、正文 `Keywords:/关键词:` 行。
- 方法词表命中（`deep learning, machine learning, transformer, bayesian, monte carlo, molecular dynamics, dft, finite element, regression, classification, clustering, optimization, simulation, experiment, survey, review, meta-analysis, case study`），归一为蛇形小写键。
- 单文件标签上限 12；每条标签带 `locator+quote`。无标签 → 空列表并计入 `uncertainty`，不硬塞泛化词。

同义合并与上下位关系只通过上述受控词表完成；未命中词不进词表。

## 7. 证据 schema（evidence_map）

```json
{"claim_id":"C0001","claim":"<subject>.<field> = <value>","subject":"<源路径>",
 "field":"document_type|title|doi|...","value":null,"basis":"pdf_text|bibtex|ris|filename|decisions|rule|extension|sha256",
 "locator":"pdf_text:<sha8>#<off> | filename:<rel> | bibtex:<rel>#field",
 "quote":"逐字片段（≤240字符）或 not_reported","method":"regex|rule|parse","confidence":"high|medium|low|conflict",
 "verified":true/false,"note":""}
```

- `quote="not_reported"` ⇒ `verified=false`、`confidence=low`；冲突 ⇒ 双方 `confidence=conflict` 并写入 `evidence.conflicts` 与 `failures.conflicts`。
- 证据来源白名单：`filename/pdf_text/text/bibtex/ris/sha256/decisions/rule/extension`。

## 8. decisions.json 结构（模型补充，可选）

```json
{
  "<sha256 或相对路径>": {
    "document_type": "journal_article", "topic": "…",
    "title": "…", "authors": ["…"], "year": 2023, "journal": "…",
    "doi": "…", "arxiv": "…", "labels": ["…"],
    "version_role": "published", "version_of": "<源路径>",
    "_evidence": {"title": {"locator": "pdf_text:…#12", "quote": "…"}}
  }
}
```

字段带 `_evidence.<field>.quote` 按事实采纳；无 quote 按低置信推断采纳并进 `pending_human`。模型必须只填能从原文定位的字段。

## 9. 幂等与回滚

- `--apply` 只复制到 `/app/output/library/`，源文件在 `/input` 原样不动。
- `state.json` 记录 `sha256 → destination`：二次运行同目标 `already_present`，不重复复制、不覆盖。
- `rollback.json` 列出本次创建的目标文件绝对路径，删除即回滚。
- 遍历排序（目录名、文件名）与哈希内容寻址保证结果确定性。

## 10. 失败场景 → 字段映射

| 场景 | 写入字段 | status |
|---|---|---|
| 不可读文件 | `failures.permission_errors` + `errors` | partial |
| 坏编码（替换字符） | 条目 `text.errors` + `degradations` | partial |
| 加密/无文本层扫描件 | `has_text_layer=false` + `failures.skipped` | 不降级 |
| 中文乱码 | `degradations`，改 gb18030/big5 重读 | 视结果 |
| 同名不同内容 | `failures.conflicts` + `-N` 后缀日志 | 不覆盖 |
| 权限不足 | `evidence.permissions.readable/writable` | partial |
| 缺 pdftotext | `degradations`，保留清单与哈希 | 不影响清单 |
| decisions 无证据 | `pending_human`，字段按低置信采纳 | partial |
