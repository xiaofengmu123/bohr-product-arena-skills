# 抽取 / 关系 / 对齐 / 查询口径与草稿格式

本文定义知识图谱的实体、关系、证据、对齐与查询口径，是 Agent 在 `/app/work/`
中写草稿 JSONL 的唯一规范。`assemble` 会按本规范逐条校验并导出。

## 1. 六类实体（只取原文真实出现对象）

| type | 含义 | 正例 | 反例（不得凭常识补） |
|-|-|-|-|
| researcher | 研究者/作者/机构 | 论文署名作者、被引作者 | 领域“代表人物” |
| material | 材料/样品/数据集/系统 | 具体材料、型号、数据集名 | 泛化的“材料体系” |
| method | 方法/技术/流程 | 具体方法名、算法、装置 | 未出现的常规手段 |
| task | 任务/问题/目标 | 具体下游任务或研究问题 | 未报告的额外目标 |
| metric | 指标/度量 | 具体评价指标、单位量 | 未报告的派生指标 |
| conclusion | 结论/发现/声明 | 原文明确结论 | 综述转述的他人结论当己方结论 |

硬规则：

1. `name` 用原文表述；`surface` 保存别名/缩写/大小写/全称变体。
2. 仅当原文明确说某对象属于两篇同一样品/同一实例时才视为同一对象；相同通用
   方法名或材料术语本身**不是**同一样品、模型实例、数据集或实验条件。
3. 未报告项与源内冲突必须保留，不得补全或静默择一。

## 2. 节点（nodes.jsonl，一行一个对象）

```json
{
  "id": "n1",
  "type": "method",
  "name": "X-ray diffraction",
  "surface": ["XRD", "x-ray diffraction"],
  "source_id": "10.xxxx/primary-doi",
  "paragraph_id": "p2",
  "quote": "X-ray diffraction",
  "evidence_strength": "direct",
  "speaker": "author_self",
  "note": ""
}
```

必填：`id`、`type`、`name`、`source_id`、`paragraph_id`、`quote`、
`evidence_strength`、`speaker`。`locator` 与 `canonical_id` 由脚本补全。

- `quote` 是**逐字**短引（≤400 字符），必须能在对应 `paragraph_id` 的正文中
  精确回溯；允许用 `...` 或 `…` 表示省略，各片段仍须按序逐字出现。
- `evidence_strength`：`direct`（原文直接陈述）｜`inferred`（从原文可推）｜
  `cited`（转述他人工作）。
- `speaker`：`author_self`（本文作者自述）｜`cited_other`（他人工作）。
- `paragraph_id` 是组织方 JATS 段落 ID，**禁止**写 PDF 页码或自造 `page 1`。

## 3. 边（edges.jsonl，一行一个对象）

关系类型：`uses`（使用）、`compares`（比较）、`outperforms`（优于）、
`supports`（支持）、`contradicts`（矛盾）、`other`（其余，须写 `note`）。

```json
{
  "id": "e1",
  "type": "uses",
  "source": "n2",
  "target": "n1",
  "source_id": "10.xxxx/primary-doi",
  "paragraph_id": "p1",
  "quote": "used X-ray diffraction",
  "evidence_strength": "direct",
  "speaker": "author_self",
  "condition": "applies to the perovskite film sample only",
  "note": ""
}
```

硬规则：

- 方向由 `source -> target` 编码，`outperforms` 必须是从胜者指向败者；
  其余类型按语义方向（使用方→被用方、支持者→被支持结论）。
- 只建原文有证据的边：共现、综述转述、推测、跨篇拼接条件/样本/数值**不构成**
  直接关系；他人工作标 `speaker=cited_other`、`evidence_strength=cited`。
- `self-loop`（source==target）不允许。
- 每条边同样带 `source_id` + `paragraph_id` + 逐字 `quote`。

## 4. 跨篇对齐（alignments.jsonl，一行一个对象）

```json
{
  "id": "a1",
  "node_a": "n1",
  "node_b": "n5",
  "decision": "merge",
  "basis": "both quote the identical dataset identifier ...",
  "evidence": [{"source_id": "...", "paragraph_id": "p2", "quote": "..."}],
  "note": ""
}
```

- `decision` ∈ `merge`｜`keep_separate`｜`unresolved`，**逐对判定**并给 `basis`。
- `merge` 必须有同标识或明确等价引文；仅 `generic_term_only` 一律不得合并，
  应判 `keep_separate` 并在 `note` 写明“同名术语，无同标识/等价证据”。
- 脚本用并查集对 `merge` 求并，导出 `canonical_nodes`（含 `merged_from` 与
  合并后的 `surface`），并把边端点重写到 canonical id；原始节点/边证据仍全部
  保留，不做静默删除。

## 5. 查询（queries.jsonl，一行一个对象）

```json
{
  "id": "q1",
  "question": "Which methods does the primary paper apply to its sample?",
  "method": "subgraph extraction over uses edges from the material node",
  "result": {"nodes": ["n1", "n2"], "edges": ["e1"]},
  "evidence": [{"source_id": "...", "paragraph_id": "p2", "quote": "..."}],
  "unknown": ["secondary paper does not report this condition"]
}
```

- 每个案例必须**实际执行 ≥3 条查询**：`question` 真实、`method` 说明检索方式、
  `result` 是结果子图、`evidence` 回原文、`unknown` 写清无法确定项（无结果也是
  合法结果，用 `unknown` 说明，而不是编造边）。
- 查询须覆盖：跨篇对齐、关系检索、证据回溯三个能力中的至少三种真实问题。

## 6. 草稿文件与 meta

| 文件 | 位置 | 格式 |
|-|-|-|
| nodes.jsonl | `/app/work/` | 每行一个节点对象 |
| edges.jsonl | `/app/work/` | 每行一个边对象 |
| alignments.jsonl | `/app/work/` | 每行一个对齐对象 |
| queries.jsonl | `/app/work/` | 每行一个查询对象 |
| meta.json | `/app/work/` | 单 JSON：`summary`、`uncertainty`、`limitations`、`pending_human`、`sources`（可选）、`change_log`（可选）及 output_contract 其余字段 |

增量原则：每完成一条证据卡就**立即追加**到对应 JSONL；`assemble` 幂等，可反复
调用，图内容确定、仅时间戳变化。
