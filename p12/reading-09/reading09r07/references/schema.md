# 抽取、关系、对齐与查询口径

本文定义本 Skill 的数据口径、JSONL 草稿格式与校验规则。最终图内容以 `nodes.jsonl` +
`edges.jsonl` 为准，其余字段由 `meta.json` 提供。

## 1. 实体（node）

六类实体只取原文真实出现的对象，不凭常识补概念：

| type | 含义 | 示例 |
|---|---|---|
| researcher | 研究者/课题组/机构 | 某作者、某实验室 |
| material | 材料/样品/数据集/系统 | 某合金、某数据集 |
| method | 方法/模型/流程/仪器 | XRD、BERT、随机森林 |
| task | 任务/实验/基准 | 文本分类、消融实验 |
| metric | 指标/测度 | accuracy、F1、IC50 |
| conclusion | 结论/发现/声明 | 方法 A 优于 B |

节点必填字段：`id`、`type`、`name`、`source_id`、`paragraph_id`、`quote`。
`name` 用原文表述；`surface` 保留别名/缩写/大小写变体（数组，可空）。
`speaker` 区分 `author_self`（作者自述）与 `cited_other`（转述他人工作）；
`evidence_strength` 取值 `direct | cited | inferred | unknown`。

## 2. 关系（edge）

关系只建原文有证据的边，方向由 `source -> target` 编码：

| type | 语义 | 条件 |
|---|---|---|
| uses | 使用/采用 | 原文说明 subject 使用了 object |
| compares | 比较 | 原文把两者放一起比较 |
| outperforms | 优于 | 原文有明确优于证据（数值/结论） |
| supports | 支持/支撑 | 原文表明一个支持另一个 |
| contradicts | 矛盾/冲突 | 原文报告两者不一致 |
| other | 其他 | 必须写 `note` 说明 |

共现、综述转述、推测不得写成直接关系；他人工作标 `speaker=cited_other`、
`evidence_strength=cited`。边必填：`id`、`type`、`source`、`target`、`source_id`、
`paragraph_id`、`quote`；可选 `condition`、`note`。

## 3. 证据溯源

每个实质 node/edge 都带独立 `source_id` + `paragraph_id` + 逐字 `quote`（≤400 字符）。
`source_id` 优先取 corpus-manifest.json 的 DOI；`paragraph_id` 是组织方 JATS 段落 ID，
**禁止写 PDF 页码**（脚本会拦截 `page 1`、`p. 2`、`第 3 页` 等模式）。
`quote` 必须能逐字回溯到对应 source 的正文；`assemble` 会做宽松逐字校验
（NFKC + 空白归一化，容忍行内公式线性化差异）。

## 4. 跨篇对齐（alignment）

逐对判定，不得把不同论文的条件/样本/数值合成一个结论：

| decision | 含义 |
|---|---|
| merge | 有同标识或明确等价引文，可合并为同一对象 |
| keep_separate | 同名术语但无合并依据，或属于不同对象/样本/数据集 |
| unresolved | 现有材料无法判断，保留并说明 |

必填：`id`、`node_a`、`node_b`、`decision`、`basis`。`merge` 必须有 `basis`；
仅凭通用术语同名（`generic_term_only`）不得判 merge。

## 5. 查询（query）

至少 3 条**实际执行**的查询；无结果也是合法结果，须写清 `unknown`。
必填：`id`、`question`、`method`；并给出结果子图
（`result_nodes` / `result_edges`）、`evidence`（证据 locator 列表）与
`unknown`（无法确定的部分）。

## 6. 草稿文件格式（写在 `/app/work`）

| 文件 | 格式 | 内容 |
|---|---|---|
| nodes.jsonl | JSONL | 每行一个 node 对象 |
| edges.jsonl | JSONL | 每行一个 edge 对象 |
| alignments.jsonl | JSONL | 每行一个 alignment 对象 |
| queries.jsonl | JSONL | 每行一个 query 对象 |
| meta.json | JSON | `summary`、`uncertainty`、`limitations`、`pending_human`、`change_log`，及 output_contract 额外字段 |

增量原则：每完成一条证据卡立即追加到对应 JSONL；`assemble` 幂等可重跑，
图内容确定，仅时间戳/运行信息变化。

## 7. 校验规则（check / assemble 执行）

1. JSONL 坏行记入 `validation.bad_jsonl_lines`，其余行继续。
2. node/edge 的 `id` 唯一；`type` 在允许集合内；`other` 边必须有 note。
3. 每个实质 node/edge 必须有 `source_id` + `paragraph_id` + 逐字 `quote`。
4. `paragraph_id` 不得形似 PDF 页码。
5. `quote` 逐字回溯：找不到 → error；材料不可读 → warning；source 未归属但
   在其他材料中找到 → warning。
6. edge 的 `source`/`target` 应能在 nodes 中找到，否则 warning。
7. alignment `merge` 必须有 `basis`。
8. 少于 3 条查询、或节点 source_id 少于 2 个 → 降级 `partial` 并写 limitations。
