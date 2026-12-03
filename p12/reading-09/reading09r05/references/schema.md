# 图谱模式与草稿文件格式

本文定义实体、关系、证据与对齐的取值口径，以及 `/app/work/` 下四类 JSONL
草稿的字段。校验脚本只认这些字段；多余字段保留但不参与判定。

## 1. 实体类型（六类，只取原文真实出现的对象）

| type | 含义 | 示例表述 |
|---|---|---|
| `researcher` | 研究者/团队/机构 | 第一作者、课题组名 |
| `material` | 材料/样品/物质/数据集 | 某合金、某数据集 |
| `method` | 方法/仪器/流程/模型 | XRD、某算法 |
| `task` | 任务/实验/研究目标 | 分类、烧结、表征 |
| `metric` | 指标/度量/评价量 | 准确率、电导率、温度 |
| `conclusion` | 结论/发现/主张 | “A 优于 B” |

`name` 用原文表述；`surface` 保留别名/缩写/大小写变体（数组）。不凭常识补
原文没有的概念，不推断补充附件或底层数据中的数值。

## 2. 关系类型与方向

| relation | 含义 | 方向约定 |
|---|---|---|
| `uses` | 主体使用对象/方法/材料 | `source -> target` |
| `compares` | 主体比较两个对象 | 比较方 -> 被比较方 |
| `outperforms` | 主体优于对象（须原文直接陈述） | 胜者 -> 败者 |
| `supports` | 一个主张支持另一主张 | 论据 -> 结论 |
| `contradicts` | 两个主张矛盾 | 主张 A -> 主张 B |
| `other` | 其他；必须写 `note` 说明 | 见 `note` |

共现、综述转述、推测不得写成直接关系；他人工作用 `speaker=cited_other`、
`evidence_strength=cited` 标注。

## 3. 证据字段（每个实质 node/edge 必须带）

- `source_id`：该条证据所属论文的标识（优先 DOI；根 DOI/标题/作者只属于
  第一篇，不得套到第二篇）。
- `source_key`：可选，所属输入文件名（如 `primary-material.json`），帮助
  回溯定位；不写则脚本按 `source_id` 回查。
- `paragraph_id`：组织方 JATS 段落 ID，**不是** PDF 页码。
- `quote`：原文逐字短引，≤400 字符，须能在正文中逐字检索到（脚本会回溯
  校验；线性化公式/上下标以正文线性化文本为准）。
- `evidence_strength`：`direct | cited | inferred | unknown`。
- `speaker`：`author_self | cited_other`。

## 4. 跨篇对齐

逐对判定，`decision` 取 `merge | keep_separate | unresolved`，并写 `basis`
（同标识或明确等价引文才可 `merge`）。仅同名通用术语（`generic_term_only`）
不得合并；不同论文的条件、样本、数值不得合成一个结论。同篇多种文件格式
不算跨篇证据。

## 5. 查询

至少 3 条实际执行的查询，字段：

- `question`（必填）
- `method`（怎么在图里找）
- `result_subgraph`（命中的 node/edge id 列表）
- `evidence`（支撑证据的段落定位或引文）
- `unknown`（无结果/无法确定的项）

无结果也是合法结果，写清 `unknown`。

## 6. 草稿 JSONL 格式（`/app/work/`）

| 文件 | 一行一条 | 关键字段 |
|---|---|---|
| `nodes.jsonl` | node | `id,type,name,surface?,source_id,source_key?,paragraph_id,quote,evidence_strength,speaker,note?` |
| `edges.jsonl` | edge | `id,source,target,relation,source_id,paragraph_id,quote,evidence_strength,speaker,note?` |
| `alignments.jsonl` | alignment | `id,entity_a,entity_b,decision,basis,note?` |
| `queries.jsonl` | query | `id,question,method,result_subgraph,evidence,unknown` |
| `meta.json` | 对象 | `summary,uncertainty,pending_human,limitations,sources` 及其他契约标量字段 |

写完一条立即追加到对应 JSONL；`assemble` 幂等可重跑。任何中途异常不得
留下不完整的 `result.json`。
