# 实体、关系、证据与中间表示 Schema

本文件定义 evidence-first-literature-kg 的全部口径。脚本只做**确定性校验与组装**，不做
二次推断；口径判断由 Agent 在抽取时按本文件执行。

## 1. 实体类型（六类，只取原文真实出现对象）

| type | 含义 | 边界 |
|-|-|-|
| `researcher` | 研究者/作者/被引团队 | 不凭常识补人；被引工作标 `speaker=cited_other` |
| `material` | 材料/样品/试剂/数据集/模型实例 | 相同通用术语不等于相同物理样品/数据集 |
| `method` | 方法/技术/算法/流程 | 方法名保留原文表述，`surface` 存缩写变体 |
| `task` | 任务/问题/目标 | 例：分类、预测、基准任务 |
| `metric` | 指标/评价量 | 例：准确率、F1；数值本身不是节点，除非原文明示 |
| `conclusion` | 结论/发现/判断 | 带证据强度；推测不得写成事实 |

实体字段（canonical entity，写入 `kg_model.json` 的 `canonical_entities`）：

```json
{
  "id": "n_p1_01", "type": "method", "name": "X-ray diffraction",
  "surface": ["XRD", "X-ray diffraction"],
  "source_id": "10.1000/paper-a", "paragraph_id": "p3",
  "quote": "X-ray diffraction", "speaker": "author_self",
  "evidence_strength": "direct", "evidence_ids": ["ev01"], "note": ""
}
```

- `id` 采用稳定命名约定 `n_<source_tag>_<seq>`（如 `n_p1_01`、`n_p2_03`），保证增量更新时
  既有编号不变；同一张图内必须唯一。
- `name` 用原文表述；`surface` 是同一对象的别名/缩写/大小写变体，**不是**不同对象的清单。

## 2. 关系类型、方向与适用条件

| type | 语义 | 方向 source→target | 反例（不得写成直接证据） |
|-|-|-|-|
| `uses` | 使用/采用 | 主体→被用对象 | 只是同一段落共现 |
| `compares` | 比较 | 比较发起方→被比较方 | 只提及两项、无比较动作 |
| `outperforms` | 优于 | 更优方→更差方 | 转述他人结论标 `cited`，不标 `direct` |
| `supports` | 支持 | 证据/方法→被支持结论 | 弱相关、无“支持/表明”等表述 |
| `contradicts` | 矛盾/冲突 | 一方→另一方 | 不同条件/样本/数值被合成为矛盾 |
| `other` | 其他 | 必须在 `note` 写清依据 | 无 note 直接判错 |

关系字段（validated relation，写入 `kg_model.json` 的 `validated_relations`）：

```json
{
  "id": "e_p1_01", "source": "n_p1_01", "target": "n_p1_02", "type": "uses",
  "condition": "film characterization", "source_id": "10.1000/paper-a",
  "paragraph_id": "p3", "quote": "We used X-ray diffraction to characterize the film.",
  "speaker": "author_self", "evidence_strength": "direct", "note": ""
}
```

## 3. 证据字段与强度

每个实质 node/edge 必须携带独立证据：`source_id`（优先 DOI）+ `paragraph_id`（JATS 段落 ID，
**禁止 PDF 页码**）+ 逐字 `quote`（≤400 字符，与线性化正文逐字一致）。

- `speaker`：`author_self`（作者自述）| `cited_other`（转述他人工作）。
- `evidence_strength`：`direct`（原文直接陈述）| `cited`（转述）| `inferred`（有据推断）|
  `unknown`（无法确认，应同步写入 `unresolved`/`unknown`）。

逐字校验规则：`quote` 归一化空白后必须是其 `source_id + paragraph_id` 对应段落的连续子串。
线性化导致的上下标差异在 `note` 说明；仍无法确认时降 `evidence_strength`，不得改写原文。

## 4. 跨篇对齐（逐对判定）

写入 `kg_model.json` 的 `alignment_decisions`，每对候选给一个 `decision`：

- `merge`：有同标识（DOI/编号）或明确等价引文；把 `candidates` 合并为一个 canonical entity，
  `basis` 写依据，`evidence` 列出双方逐字引文。
- `keep_separate`：同名术语但**无**同标识/等价证据，或明确是不同对象（不同样品/数据集/条件）。
- `unresolved`：证据不足，无法判定；写入 `unresolved` 并说明缺什么。

```json
{
  "id": "al01", "candidates": ["n_p1_01", "n_p2_01"], "decision": "merge",
  "basis": "same method name and explicit equivalence quotes in both papers",
  "evidence": [{"source_id": "10.1000/paper-a", "paragraph_id": "p3", "quote": "X-ray diffraction"},
               {"source_id": "10.1000/paper-b", "paragraph_id": "p1", "quote": "X-ray diffraction"}],
  "note": ""
}
```

禁止：`generic_term_only`（仅术语同名）判 `merge`；把不同论文的条件/样本/数值合成一个结论。

## 5. 查询（≥3 条，实际执行）

查询写入 `queries.jsonl`，只声明 `question + method + params`；结果子图由脚本在组装后的图上
**真实计算**并回填 `subgraph/evidence/unknown`。

| method | params | 语义 |
|-|-|-|
| `neighbors` | `node` 或 `name`、`max_hops` | 起点出发的邻域子图 |
| `relation_filter` | `relation`、可选 `source_id` | 某类关系的全部边与两端节点 |
| `label_match` | `term`、可选 `node_type` | 名称/surface 子串匹配的节点 |

无结果也是合法结果：`unknown` 写清原因（如“无该类关系”），不伪造结果子图。

## 6. 中间表示与草稿文件格式

工作目录 `/app/work`（默认）内放置草稿，全部为可逐行/可整体读的 UTF-8 文本：

- `plan.json`（计划层，可整体读）：`case_id`、`budget`、`inputs`、`corpus`、`reading_plan`、
  `entity_targets`、`relation_targets`、`query_seeds`、`checkpoints`。
- `evidence_records.jsonl`（证据层，逐行追加）：每条
  `{"id","kind","source_id","paragraph_id","quote","speaker","strength","ref"}`，
  `kind ∈ {entity,relation,alignment,claim}`，`ref` 指向其支撑的 node/edge/alignment id。
- `kg_model.json`（模型层，即 figure_model）：`canonical_entities`、`validated_relations`、
  `alignment_decisions`、`conflicts`、`unresolved`。
- `queries.jsonl`（查询层）：见第 5 节。
- `state.json`：`init` 写入，记录 `case_id/contract_keys/status/step`，供恢复。

## 7. 组装与增量更新

`assemble` 只读取 `kg_model.json` 生成 `graph`，再执行 `queries.jsonl`；不改动模型、不推断。
新增论文时：保留既有 `n_*`/`e_*` 编号与 `evidence_records.jsonl` 既有行，追加新 evidence 行与
新 canonical entities/relations，补充新的 `alignment_decisions`；冲突写入 `conflicts`，无法
判定写入 `unresolved`。重复运行同一输入，`graph` 内容逐字节一致（仅时间戳变化）。
