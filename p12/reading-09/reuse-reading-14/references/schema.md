# 图谱 Schema 与字段契约（供 Agent 抽取时对照）

本文件是 `scripts/graph.py` 中受控词表与校验规则的展开说明。抽取时逐条对照，
写盘前用 `python3 scripts/main.py check` 校验。脚本只做形式校验（字段齐全、
受控词表合法、引文逐字可回溯），语义对错仍由 Agent 依据原文判断。

## 1. 实体类型（node.type）

| type | 含义 | 示例 |
|-|-|-|
| `researcher` | 研究者、机构、作者 | 某通讯作者、某实验室 |
| `material` | 材料、化合物、样品、数据集、模型实例 | 某合金、某公开数据集、某预训练模型 |
| `method` | 方法、流程、算法、实验方案 | 某种合成工艺、某种评价协议 |
| `task` | 任务、问题设定 | 图像分割、问答 |
| `metric` | 指标、数值、评分 | 精度、误差、样本量 |
| `conclusion` | 结论、论断 | 作者提出的主张 |
| `other` | 无法归入以上六类的实体，须写 `note` | — |

`name` 用原文中的规范表述；`surface` 保留出现过的别名/缩写/大小写变体（数组）。
不要凭常识补写原文没有的对象；一个实体必须能指回至少一处原文片段。

## 2. 关系类型（edge.type）与方向

方向由 `source -> target` 编码，先写清楚再落盘。

| type | 方向含义 | 仅当 |
|-|-|-|
| `uses` | A 使用 B | 原文直接陈述 A 采用了 B |
| `compares` | A 与 B 比较 | 原文直接比较二者 |
| `outperforms` | A 优于 B | 原文报告 A 相对 B 更好，且条件可比 |
| `supports` | A 支持 B（结论） | 原文以 A 佐证 B |
| `contradicts` | A 与 B 矛盾 | 原文或跨篇直接冲突 |
| `other` | 其他，须写 `note` | 明确说明类型含义 |

共现、综述转述、推测都不是直接关系证据：此类内容不得建立 `uses/compares/
outperforms/supports/contradicts` 边。他人工作用 `speaker="cited_other"`、
`evidence_strength="cited"` 标注，不得冒充作者自述结论。

## 3. 证据绑定（每个实质 node / edge 必填）

| 字段 | 说明 |
|-|-|
| `source_id` | 该证据来自哪篇论文：优先用 `corpus-manifest.json` 中的 DOI；缺省用 `primary` / `secondary`。根 DOI/标题/作者只属于第一篇，不得套给第二篇 |
| `paragraph_id` | 组织方 JATS 段落 ID（如 `p1`、`sec2.p3`），不是 PDF 页码。本包无 PDF 页码，禁止写 `1`、`p.1`、`page 2` 之类页码 |
| `quote` | 逐字短引（≤400 字符）。正文公式/上下标已被线性化，引文按线性化后的文本照抄 |
| `evidence_strength` | `direct`（原文直接陈述）/ `cited`（转述他人）/ `contextual`（共现，仅可用于 node，边不用） |
| `speaker` | `author_self` / `cited_other` / `mixed` |
| `condition`（可选） | 关系适用条件，如剂量、温度、数据集规模，防止跨条件合并 |

## 4. 跨篇对齐（work/alignments.jsonl）

同一概念在不同论文中的别名、缩写、大小写、同名冲突，逐对判定，每条一个对象：

| 字段 | 说明 |
|-|-|
| `a`, `b` | 两个候选（节点 ID 或原文表述） |
| `decision` | `merge`（合并为同一实体）/ `keep_separate`（保持分离）/ `unresolved`（证据不足） |
| `basis` | `same_identifier`（同 DOI/CAS/登记号/URL）/ `explicit_equivalence`（原文明确全称=缩写）/ `same_physical_instance`（同一具体样品/数据集/模型实例，需引文）/ `generic_term_only`（仅通用术语同名）/ `distinct_instance`（明确不同实例）/ `ambiguous` |
| `cross_paper` | `true`（来自两篇）/ `false`（同篇内） |
| `quote` | 合并/分离依据的逐字引文 |

**硬规则**：两篇论文出现相同通用方法/材料术语，不等于使用了相同物理样品、模型
实例、数据集或实验条件。跨篇 `merge` 必须有 `same_identifier` 或
`explicit_equivalence` 引文；`generic_term_only` 只能判 `keep_separate` 或
`unresolved`（脚本会报 error）。不强迫每个别名都合并；不把不同论文的条件、样本
和数值结果合并成一个结论。

## 5. 查询（work/queries.jsonl）

至少 3 条**实际执行**的查询，每条：

| 字段 | 说明 |
|-|-|
| `id` / `question` | 自然语言问题 |
| `method` | 实际执行方式，如“沿 `supports` 边从节点 X 反向遍历” |
| `result_node_ids` / `result_edge_ids` | 结果子图的节点/边 |
| `evidence` | 结果支撑证据数组，每项含 `source_id` + `paragraph_id` + `quote` |
| `unknown` | 无法确定的关系/数值，如实列出 |

查询要覆盖三类真实需求：如“某材料使用了哪些方法”“某结论有哪些支持证据”
“两篇对同一指标的报告是否一致”。无结果也是合法结果，但要写 `unknown` 说明。

## 6. 草稿文件（Agent 增量写盘，全部位于 /app/work）

| 文件 | 内容 |
|-|-|
| `nodes.jsonl` | 每行一个 node 对象，可逐条 append |
| `edges.jsonl` | 每行一个 edge 对象 |
| `alignments.jsonl` | 每行一个对齐判定 |
| `queries.jsonl` | 每行一个查询 |
| `meta.json` | `case_id`、`status`、`summary`、`sources`、`uncertainty`、`limitations`、`change_log`，以及 `contract`（回填 case.json 的 output_contract 各字段） |

`python3 scripts/main.py init` 已写入骨架与 `state.json`；每完成一批证据卡就追加到
对应 JSONL，避免丢失。`python3 scripts/main.py assemble` 统一校验并导出。

## 7. 导出产物（/app/output）

`result.json`（主结果）、`graph.json`、`graph.csv`、`graph.graphml`、
`evidence_cards.jsonl`、`report.md`。GraphML 可用 yEd/Gephi/NetworkX 直接打开。
