# 图谱 schema 与证据口径

本文档定义中间账本（ledger）与最终产物的字段口径。所有规则可被 `scripts/core_impl.py`
的校验器机器执行，也可被 Agent 直接阅读执行。

## 1. 中间表示：追加式账本

本 Skill 用**单一追加式账本** `ledger.jsonl` 作为唯一中间表示（区别于“多份 nodes/edges/
alignments JSONL + meta”的分文件方案）。每行是一条事实记录，`op` 表示记录类型，
`id` 在同类记录内唯一。追加相同 `(op, id)` 的新行即“覆盖”，旧行保留在账本里作审计，
`assemble` 取最新一条并把覆盖事件写入 `change_log`。这是增量更新的基础：加入新论文时
只追加新记录，既有 `id` 不变，合并或冲突用新记录声明。

每行 JSON 必须有 `op` 与 `id`。`op` ∈ `entity | relation | alignment | query | meta`。
同一记录里不得出现 PDF 页码式定位（见 2.3）。

## 2. 证据字段（entity / relation 必填）

| 字段 | 含义 | 约束 |
|---|---|---|
| `source_id` | 独立论文标识，优先取 `corpus-manifest.json` 的 DOI | 每篇独立；根 DOI 只属于第一篇 |
| `paragraph_id` | 组织方 JATS 段落 ID | 非空；禁止 `page 1`、`p. 1`、纯数字等页码式写法 |
| `quote` | 原文逐字短引 | ≤400 字符；`assemble` 会做逐字回溯校验 |
| `evidence_strength` | `direct`（作者自述直接证据）/ `cited`（转述他人工作）/ `inferred`（推断） | 转述不得当直接证据 |
| `speaker` | `author_self` / `cited_other` | 区分作者自述与他人转述 |

`paragraph_id` 是 JATS 段落 ID（如 `p1`、`sec2-p3`），不是实际 PDF 页码。本包不提供
PDF 页码；`p1` 这类裸标识合法，`p. 1`、`p 1`、`page 1`、纯数字会触发错误。

### 2.1 逐字回溯

`assemble` 先按 `source_id + paragraph_id` 在该段文本中精确匹配（空白折叠后）`quote`；
段落内未命中则在同源全文再找，命中降为 warning（“段落定位与引文不一致”）；仍不命中且
去掉空格后可命中，warning 标注线性化差异；完全命中不了则 error，该记录被剔除出有效集合，
其余记录继续。来源文本不可用时只给 warning，不误报。

### 2.2 实体（op=entity）

`type` ∈ `researcher | material | method | task | metric | conclusion`，`name` 用原文
表述，`aliases`（可选）保留缩写/全称/大小写变体。只抽取原文真实出现的对象，不凭常识
补概念；同一通用术语出现在两篇，不代表是同一物理样品/模型实例/数据集/实验条件。

### 2.3 关系（op=relation）

`type` ∈ `uses | compares | outperforms | supports | contradicts | other`，方向由
`source -> target` 编码。只建原文有证据的边；共现、综述转述、推测不得当直接关系。
`outperforms` 必须来自原文明确的比较结论，且比较双方属于同一论文的实验/模型实例，
不得把两篇的条件、样本、数值合成一个结论。`other` 必须写 `note`。`condition`（可选）
写适用条件。

### 2.4 对齐（op=alignment）

对跨篇候选同一概念**逐对判定** `merge | keep_separate | unresolved`，并给 `basis`：
- `merge`：必须有同标识（DOI/统一编号）或明确等价引文；
- `keep_separate`：同名术语但无同标识/等价证据（`generic_term_only` 一律不得合并）；
- `unresolved`：证据不足以判定。

`basis` 为 `generic_term_only` 且 `decision=merge` 会被校验器判错。

### 2.5 查询（op=query）

`question` + `method` 必填；`result_node_ids` / `result_edge_ids` 是结果子图；
`evidence` 是支撑证据列表（每条含 `source_id + paragraph_id + quote`）；无结果也是合法
结果，写清 `unknown`。全图至少 3 条**实际执行**的查询。

### 2.6 meta（op=meta）

`data` 内可放 `contract_values`（output_contract 中非 graph/queries/alignments 的字段值）、
`summary`、`uncertainty`、`limitations`、`pending_human`。

## 3. 最终产物

`assemble` 从账本推导并导出：

- `/app/output/result.json` — `case_id` + output_contract 全部字段 + `status` /
  `sources` / `uncertainty` / `limitations` / `pending_human` / `change_log` / `validation`
- `/app/output/graph.json` — `{nodes, edges}`
- `/app/output/graph.graphml` — 可编辑图文件（纯文本，标准库生成）
- `/app/output/graph_nodes.csv`、`graph_edges.csv` — 表格视图
- `/app/output/evidence_cards.jsonl` — 每个 node/edge/alignment/query 一张证据卡
- `/app/output/report.md` — 可读报告

`status` 取值：`ok | partial | insufficient_evidence | input_error`。

## 4. 硬规则（违反即错）

1. 根 DOI/标题/作者只属于第一篇，不得套到第二篇。
2. 每篇正文行内公式/上下标已线性化；核对用 `secondary-publisher.xml`，不据此编数值。
3. 不提供图像像素/补充附件/底层临床或实验数据，不得推断其中数值。
4. 未报告项与源内冲突必须保留，不得补全或静默择一；冲突写 `unknown` 或 `limitations`。
5. 不编造 DOI、数值、分数、运行结果或科学数据。
