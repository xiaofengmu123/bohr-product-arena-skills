# 图谱口径、草稿格式与检查细则

本文是 `SKILL.md` 第 5 节的完整规范，Agent 建图时逐条遵守；`scripts/core.py` 按此口径校验。

## 1. 实体六类（只取原文真实出现对象）

| type | 含义 | 判断要点 |
|-|-|-|
| `researcher` | 研究者/团队/机构 | 作者自述或他人工作，区分 `speaker` |
| `material` | 材料/样品/物质 | 具体物理样品、化合物、器件、数据集 |
| `method` | 方法/技术/流程 | 实验、计算、表征方法 |
| `task` | 任务/目标/研究问题 | 论文要解决的任务或评测任务 |
| `metric` | 指标/度量 | 准确率、效率、浓度等可量化指标 |
| `conclusion` | 结论/发现/论断 | 论文明确给出的结果性陈述 |

- `name` 用原文表述；`surface` 保留别名、缩写、大小写变体（列表或字符串）。
- 不凭常识补概念；材料里没有的实体不建节点。
- 他人转述的工作建节点时标 `speaker=cited_other`、`evidence_strength=cited`。

## 2. 关系五类（+other，方向 source→target）

| type | 含义 | 允许条件 |
|-|-|-|
| `uses` | source 使用 target | 原文明确“用 A 做 B” |
| `compares` | source 与 target 比较 | 原文明确比较两者 |
| `outperforms` | source 优于 target | 原文明确给出优劣，且条件一致 |
| `supports` | source 支持 target | 原文证据支撑结论 |
| `contradicts` | source 与 target 矛盾 | 原文明确冲突/相反 |
| `other` | 其他有证据关系 | **必须写 `note` 说明类型** |

- 共现、综述转述、作者推测**不是**直接关系，不得写成上述五类（可标 `other`+note 或干脆不建边）。
- 跨篇数值/条件/样本**不得**合成一个结论；比较须写 `condition`（如“不同器件、不可直接比较”）。

## 3. 字段契约

**node（nodes.jsonl 每行）**

| 字段 | 必需 | 说明 |
|-|-|-|
| `id` | 是 | 唯一，如 `n1`；跨文件稳定 |
| `type` | 是 | 六类之一 |
| `name` | 是 | 原文表述 |
| `source_id` | 是 | 独立论文 DOI（取 corpus-manifest） |
| `paragraph_id` | 是 | JATS 段落 ID，**禁 PDF 页码** |
| `quote` | 是 | 逐字短引，≤400 字符 |
| `surface` | 否 | 别名/缩写/大小写变体 |
| `speaker` | 否 | `author_self`/`cited_other`/`unknown` |
| `evidence_strength` | 否 | `direct`/`cited`/`inferred`/`unknown` |
| `note` | 否 | 合并依据、条件、歧义说明 |

**edge（edges.jsonl 每行）**：必需 `id/source/target/type/source_id/paragraph_id/quote`；可选 `condition/speaker/evidence_strength/note`。`source`/`target` 是 node `id`。

**quote 逐字**：从 `material.json` / 两篇正文中复制原片段，行内公式/上下标按已线性化文本。`assemble` 会对每个 quote 做回溯校验；失败将把 `evidence_strength` 降为 `degraded` 并记 warning。

## 4. 跨篇对齐（alignments.jsonl 每行）

| 字段 | 必需 | 说明 |
|-|-|-|
| `id` | 是 | 如 `a1` |
| `pair` | 是 | `[node_id, node_id]` |
| `decision` | 是 | `merge` / `keep_separate` / `unresolved` |
| `basis` | 是 | 判断依据，含引文/同标识说明 |
| `source_id`/`paragraph_id`/`quote` | 否 | 支持依据的证据 |

- `merge` 仅当有**同标识**（DOI/登记号/明确等价引文）时允许；`generic_term_only`（仅术语同名）**不得 merge**。
- 同名但不同论文不同样品/模型/数据集 → `keep_separate`，note 写明“同名术语，无同标识/等价证据”。
- 证据不足无法判定 → `unresolved`，写清缺口。

## 5. 查询（queries.jsonl 每行，≥3 条）

| 字段 | 必需 | 说明 |
|-|-|-|
| `question` | 是 | 真实可答的问题 |
| `method` | 是 | 执行方式（子图检索/对齐回查等） |
| `results` | 是 | 结果子图：`node_ids`/`edge_ids`/`alignment_ids` 等 |
| `evidence` | 是 | 支撑证据列表，每项带 `source_id+paragraph_id+quote` |
| `unknown` | 是 | 无法确定项；无结果也是合法结果，写清原因 |

## 6. 草稿文件格式（/app/work）

```text
/app/work/nodes.jsonl      每行一个 node
/app/work/edges.jsonl      每行一个 edge
/app/work/alignments.jsonl 每行一个 alignment
/app/work/queries.jsonl    每行一个 query
/app/work/meta.json        可选：status/summary/sources/uncertainty/pending_human/limitations/change_log
```

`meta.json` 缺省时由 `assemble` 派生：`status` 按“无节点→insufficient_evidence；有 errors/bad 行→partial；否则 ok”；`summary` 生成统计摘要。

## 7. 冲突、未报告与增量

- 源内冲突：两条都保留，`note`/`uncertainty` 标 `source_conflict`，不静默择一。
- 未报告：写 `unknown` 或 `not_reported`，不补全。
- 增量更新：新论文加入时保留既有 `id` 与节点，新增节点用新 `source_id`；对候选同名项走第 4 节对齐判定，记录新增/合并/冲突处置。

## 8. 最小调用示例（示意，非正式案例结果）

```bash
python3 -B scripts/main.py init
# Agent 逐条追加草稿，示例一行：
# {"id":"n1","type":"method","name":"spin coating","source_id":"10.xxxx/yyy","paragraph_id":"p2","quote":"...原文片段...","evidence_strength":"direct","speaker":"author_self"}
python3 -B scripts/main.py check
python3 -B scripts/main.py assemble
python3 -B scripts/main.py finalize
```

示意输出（`assemble`）：

```text
assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3 errors=0 warnings=0 bad_jsonl=0
```

以上数值仅为示意，不冒充任何正式案例结果。
