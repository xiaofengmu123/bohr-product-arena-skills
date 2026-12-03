# 抽取、关系、对齐与查询口径 + 草稿格式

## 1. 实体口径（六类，只取原文真实对象）

| type | 含义 | 反例（不得抽取） |
|-|-|-|
| researcher | 原文出现的作者/被引研究者/机构 | 凭常识补的"领域专家" |
| material | 具体材料、化合物、样品、数据集 | 只出现"材料"泛称而无具体对象 |
| method | 具体方法、模型、算法、表征手段 | 综述里泛提"深度学习方法" |
| task | 具体任务/实验/评测目标 | 无关的领域任务 |
| metric | 具体指标、数值结果、单位 | 未报告的数值 |
| conclusion | 原文明确陈述的结论/主张 | 推断或转述他人的结论当作自述 |

`name` 用原文表述（含大小写/缩写）；`surface` 是同一对象的别名/缩写/全称变体列表；
`speaker`：`author_self`（作者自述）或 `cited_other`（转述他人）；`evidence_strength`：
`direct`（原文直接陈述）/`cited`（引用他人工作）/`inferred`（仅结构信息，不得当结论）。

## 2. 关系口径（五种 + other）

- `uses`：A 使用了 B（材料/方法/数据）。
- `compares`：A 与 B 进行比较，方向 `被比较者 -> 参照者` 由原文语义编码，须写 `condition`。
- `outperforms`：A 优于 B，必须来自原文直接比较，不得由多个数字自行相减。
- `supports`：A 支持 B（证据→结论），不得把共现当支持。
- `contradicts`：A 与 B 矛盾，必须原文明确冲突，源内冲突也要成边并标注。
- `other`：仅当确有证据且五类不适用，必须在 `note` 写明依据。

共现、综述转述、推测、同一句话里相邻出现都不构成直接关系；方向编码进 `source -> target`。

## 3. 对齐口径（逐对判定，不强迫合并）

| decision | 触发条件 | basis 要求 |
|-|-|-|
| merge | 同标识（DOI/数据集 ID/规范名）或明确等价引文 | 引两处原文短引 |
| keep_separate | 同名但无同标识/等价证据；`generic_term_only` | 写明"同名术语，无等价证据" |
| unresolved | 证据不足，需要人工确认 | 写明缺口 |

`generic_term_only`（只有通用方法/材料术语相同）**永远不得 merge**。不把不同论文的条件、
样本、数值合成一个结论；只存在同篇多种文件格式不算跨篇证据。

## 4. 查询口径

每条查询至少含 `question`、`method`（如 `node_filter`/`neighbor_traversal`/
`evidence_lookup`）、`result_nodes`、`result_edges`、`evidence`（回原文）、`unknown`
（无结果或无法确定的项）。≥3 条**实际执行**；无结果也是合法结果。

## 5. 证据溯源规则

- 每个实质 node/edge 用独立 `source_id`（优先 DOI）+ `paragraph_id`（JATS 段落 ID）+
  `quote`（逐字短引，≤400 字符）。
- `quote` 必须与材料正文逐字一致，脚本只容忍空白/换行差异；线性化差异在 `note` 说明。
- 段落 ID 禁止写 PDF 页码（`page 1`、纯数字、`p. 1` 等会被 `check` 拦下）。
- 源内冲突、未报告项保留为 `unknown`/`note`，不得补全。

## 6. 草稿文件格式（`/app/work/`，逐条 JSONL）

**nodes.jsonl**（每行一个对象）：

```json
{"id":"n1","type":"method","name":"X-ray diffraction","surface":["XRD"],
 "source_id":"10.xxxx/yyy","paragraph_id":"p2","quote":"原文逐字片段",
 "evidence_strength":"direct","speaker":"author_self","note":""}
```

**edges.jsonl**：

```json
{"id":"e1","source":"n1","target":"n2","relation":"uses",
 "source_id":"10.xxxx/yyy","paragraph_id":"p3","quote":"原文逐字片段",
 "evidence_strength":"direct","speaker":"author_self","condition":"适用条件","note":""}
```

**alignments.jsonl**：

```json
{"id":"a1","node_a":"n1","node_b":"n7","decision":"keep_separate",
 "basis":"同名术语，无同标识/等价证据","evidence":[{"source_id":"...","paragraph_id":"...","quote":"..."}],
 "note":""}
```

**queries.jsonl**：

```json
{"id":"q1","question":"哪些方法使用了材料 M？","method":"neighbor_traversal",
 "result_nodes":["n1","n2"],"result_edges":["e1"],
 "evidence":[{"source_id":"...","paragraph_id":"...","quote":"..."}],
 "unknown":["未报告的条件"]}
```

**meta.json**（含契约字段值）：

```json
{"case_id":"...","status":"ok","summary":"一句话结论",
 "uncertainty":[],"limitations":[],"pending_human":[],"sources":[],
 "change_log":[{"seq":0,"event":"init","note":"骨架落盘"}],
 "contract":{"summary":"...","自定义契约键":"..."}}
```

- `graph`/`queries`/`alignments` 由脚本从四个 JSONL **确定性生成**，不必写进 meta；
  `summary` 与其他契约键从 `meta.contract` 或 `meta` 同名键取值。
- `id` 全局唯一、稳定（`n1,n2,…`），增量更新时保留既有编号，新增/合并/冲突写 `note`。
- 每条写完立即追加；脚本用 `utf-8-sig` 容错读取，坏行记入 `validation.bad_jsonl_lines`。

## 7. 校验规则（`check`/`assemble` 自动执行）

- 必填缺失、类型/关系/decision 非法、`id` 重复、边引用不存在的节点、页码式段落 ID、
  引文逐字回溯失败 → `validation.errors`（`assemble` 仍写合法 partial，status 降级）。
- 段落 ID 未收录、来源文本不可得、`quote` 超 400 字符 → `validation.warnings`。
- 引文回溯：先按 `source_id` 定位对应正文，逐字（空白折叠后）子串匹配；正文不可得则
  退回全量材料联合文本，匹配范围写入 `validation.quote_verification`。
