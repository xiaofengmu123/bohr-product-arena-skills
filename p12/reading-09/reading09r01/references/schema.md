# Schema：实体、关系、对齐、查询与证据映射

本文是 Skill 的**口径规范**。所有草稿与最终产物字段以本文为准；脚本
`scripts/main.py` 会按本文做词表校验与逐字回溯。位置一律使用组织方 JATS
段落 ID（如 `p1`、`sec2-p3`），**禁止**写 PDF 页码（`page 1`、`p. 2`、纯数字）。

## 1. 来源与段落定位（source binding）

- `source_id`：优先取 `corpus-manifest.json` 中各篇的 DOI；DOI 缺失才用
  文件内声明的稳定标识。**根 DOI/title/authors 只属于第一篇**
  （`primary-material.json`），不得套到第二篇；`secondary-material.json`
  的标识以其在 manifest 中的条目为准。
- `paragraph_id`：JATS 段落 ID，原样取自材料，不自行编号为页码。
- `quote`：从该段落复制的**逐字短引**，≤400 字符；线性化公式/上下标按材料
  原文照抄。允许用 `…` 或 `...` 省略中间片段，省略号两侧必须是原文连续片段。
- `speaker`：`author_self`（作者自述）或 `cited_other`（作者转述他人工作）。
  转述他人工作不得当直接证据，应 `evidence_strength=cited` 并标 `cited_other`。

## 2. 实体（nodes）

六类，**只取原文真实出现的对象**，不凭常识补概念：

| type | 含义 | 示例（须原文出现） |
|-|-|-|
| `researcher` | 研究者/机构/团队 | 作者、被引作者 |
| `material` | 材料/样品/数据集/模型实例 | 特定催化剂、数据集名 |
| `method` | 方法/技术/流程 | sol-gel、XRD |
| `task` | 任务/研究目标 | 合成、分类、回归 |
| `metric` | 指标/测量值来源 | yield、准确率 |
| `conclusion` | 结论/发现 | 明确断言的句级结论 |

节点字段：`id`、`type`、`name`（原文表述）、`surface`（别名/缩写/大小写变体，
可空列表）、`source_id`、`paragraph_id`、`quote`、`speaker`、
`evidence_strength`、可选 `note`、`unknown`、`conflicts`。

**同名/同缩写不等于同一对象**：`catalyst C1` 与 `C-1`、两个不同数据集、
两篇论文各自的样品，除非有同标识或明确等价引文，否则保持分离。

## 3. 关系（edges）

六种，方向由 `source -> target` 编码；只建**原文有证据**的边：

| relation | 方向语义 | 判定门槛 |
|-|-|-|
| `uses` | 主体使用/采用方法或材料 | 原文直接表述“使用/采用/用…合成” |
| `compares` | 主体与对象比较 | 原文直接比较 |
| `outperforms` | 主体优于对象 | 原文明确“优于/超过” |
| `supports` | 主体支持对象结论 | 原文明确支持关系 |
| `contradicts` | 主体与对象矛盾 | 原文明确矛盾/相反 |
| `other` | 其他有证据关系 | 必须写 `note` 说明 |

共现、综述转述、推测**不得**写成直接关系；他人工作用 `cited`。
边字段：`id`、`source`、`target`、`relation`、`source_id`、`paragraph_id`、
`quote`、`speaker`、`evidence_strength`、可选 `condition`（适用条件）、`note`。

## 4. 跨篇对齐（alignments）

逐对判定三选一，**每条都要 `basis`**：

- `merge`：有同标识（同一 DOI/注册号/型号）或明确等价引文，才合并；合并后
  保留两个来源各自的 locator，不把条件/样本/数值合成一个结论。
- `keep_separate`：同名术语但无同标识/等价证据（`generic_term_only`），或
  明确是不同物理样品/模型实例/数据集/实验条件。
- `unresolved`：证据不足以判断，如实保留。

对齐字段：`id`、`node_a`、`node_b`、`decision`、`basis`、`evidence`
（locator 数组）、可选 `note`。

## 5. 查询（queries）

至少 3 条**实际执行**的查询（遍历草稿节点/边后作答），每条：

```json
{"id": "q1", "question": "...", "method": "edge traversal / keyword match",
 "result_node_ids": ["n1"], "result_edge_ids": ["e1"],
 "evidence": [{"source_id": "...", "paragraph_id": "...", "quote": "..."}],
 "unknown": ["..."]}
```

- `method` 写实际做法，不写“假设”。
- 无结果也是合法结果：`result_node_ids=[]` 并在 `unknown` 说明。
- `evidence` 每条同样带 locator + 逐字 quote。

## 6. 证据映射（evidence_map，本版强化项）

`evidence_map` 是**每条结论的证据台账**，粒度比单个 quote 更细。每个结论
（node/edge/alignment/query/summary）至少一条 entry：

```json
{"claim_id": "n1", "kind": "node", "target_ref": "n1",
 "claim": "method: sol-gel",
 "locators": [
   {"source_id": "10.x/y", "paragraph_id": "p1", "quote": "sol-gel",
    "char_offset": 31, "role": "direct", "strength": "direct"}],
 "unknown": [], "conflicts": [], "status": "verified"}
```

- `locators[*]` 必须含 `source_id + paragraph_id + 逐字 quote`；脚本会回原文
  校验并自动补 `char_offset`（normalized 文本中的起始字符偏移）与
  `trace_status`（`ok/missing/mismatch`）。
- `role`：`direct`（直接证据）/`context`（上下文）/`definition`（定义）。
- `strength`：`direct`/`cited`/`inferred`。
- `status`：`verified`（quote 命中）/`unverified`（材料缺失无法核）/
  `mismatch`（文本在但 quote 不逐字匹配，必须修）。
- `conflicts`：同一指标/对象在源内或跨源不一致时，**两边都记录**并标冲突，
  不静默择一。

## 7. 草稿文件（/app/work，JSONL 逐行追加）

| 文件 | 每行内容 | 必需字段 |
|-|-|-|
| `nodes.jsonl` | 节点 | id,type,name,source_id,paragraph_id,quote,speaker,evidence_strength |
| `edges.jsonl` | 边 | id,source,target,relation,source_id,paragraph_id,quote |
| `alignments.jsonl` | 对齐 | id,node_a,node_b,decision,basis |
| `queries.jsonl` | 查询 | id,question,method,result_node_ids,result_edge_ids,evidence,unknown |
| `evidence.jsonl` | 证据条目（summary 结论等） | claim_id,kind,claim,locators |
| `meta.json` | summary/sources/uncertainty/limitations/pending_human/output_contract | — |
| `change_log.jsonl` | 增量记录（可选） | ts,event,note |

增量原则：每完成一条证据卡就**立即追加**一行；`assemble` 可重复调用、幂等，
图内容确定，仅时间戳变化。

## 8. 最终产物（/app/output）

`result.json`（主产物）+ `graph.json`、`graph.csv`、`graph.graphml`、
`evidence_cards.jsonl`、`evidence_map.json`、`report.md`（可打开、可编辑、
可复核）。`graph.graphml` 可用 yEd/Gephi 打开；CSV 用 Excel 打开。
