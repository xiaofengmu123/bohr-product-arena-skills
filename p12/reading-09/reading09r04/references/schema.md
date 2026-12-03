# 图谱 Schema：实体、关系、证据、对齐、查询与不确定性

本文件是 `SKILL.md` 第 5、6 节的口径细则，也是 `scripts/core_impl.py` 校验器的依据。所有词表以脚本内的 `ALLOWED_*` 常量为准，二者保持一致。

## 1. 实体类型（六类，只取原文真实对象）

| type | 含义 | 示例表述（保留原文） | 备注 |
|-|-|-|-|
| `researcher` | 研究者/作者/被引工作主体 | "Zhang et al." | 区分作者自述与他处转述靠 `speaker` |
| `material` | 材料/样品/化合物/数据集/模型实例 | "Co3O4 nanoparticles" | 通用材料术语 ≠ 同一物理样品 |
| `method` | 方法/技术/算法/协议 | "sol-gel", "X-ray diffraction" | 通用方法术语 ≠ 同一实现 |
| `task` | 研究任务/目标/问题 | "catalytic conversion" | 以原文表述为准 |
| `metric` | 指标/测量/数值结果 | "92% conversion", "RMSE" | 数值必须来自原文，不得推断 |
| `conclusion` | 结论/发现/断言 | "the catalyst outperforms ..." | 保留源内冲突，不静默择一 |

**`name` 用原文表述；`surface` 保留别名/缩写/大小写/全称简称变体。** 不得凭常识补概念（例如原文只有 "the catalyst"，不得造 "platinum catalyst"）。

## 2. 关系类型（方向由 `source → target` 编码）

| relation | 含义 | 方向/条件要求 |
|-|-|-|
| `uses` | 使用/采用（方法、材料、数据集） | 原文明确"用了/采用/通过" |
| `compares` | 比较（同篇或明确对象间） | 原文明确两对象被比较；跨篇比较仅在原文如此表述时才可 |
| `outperforms` | 优于（性能/指标） | 原文明确给出优劣结论与条件 |
| `supports` | 支持（结论/假设被证据支持） | 原文明确支持关系 |
| `contradicts` | 矛盾（结果/结论相冲突） | 原文明确冲突，且两处证据都保留 |
| `other` | 其他 | **必须写 `note`** 说明具体语义 |

**禁止**：把共现、综述转述、推测写成直接关系；他人工作标 `speaker=cited_other`、`evidence_strength=cited`。跨篇数值"92% vs 88%"若原文未直接比较，不得写成 `outperforms`；最多在 `note`/`limitation` 中标注"跨篇数值对照为合成，不属事实断言"。

## 3. 证据绑定（每个实质 node/edge 必填）

- `source_id`：论文标识，优先取 DOI（来自 `corpus-manifest.json`）
- `paragraph_id`：组织方 JATS 段落 ID（**不是 PDF 页码**；无则 `"unknown"`）
- `quote`：逐字短引，≤400 字符，须能回溯到对应段落
- `evidence_strength`：`direct`（原文直接陈述）| `cited`（转述他人工作）| `inferred`（仅可推断，须在 note 说明推理）
- `speaker`：`author_self` | `cited_other` | `ambiguous`

`assemble` 会做逐字回溯校验：先精确匹配，再做空白折叠匹配（适配行内公式线性化/换行）。校验失败记为 ERROR，`check` 会指出需回原文修正。

## 4. 跨篇对齐（逐对判定）

| decision | 含义 | 前置条件 |
|-|-|-|
| `merge` | 合并为同一节点 | 有同标识（DOI/ID）或明确等价引文；`basis` 必填 |
| `keep_separate` | 保持独立节点 | 无合并依据；同名通用术语、不同论文不同样品必须这样判 |
| `unresolved` | 无法判定 | 证据不足，写 `note` 与 `unknown` |

**`generic_term_only`（同名通用术语但无同标识/等价证据）不得 `merge`。** 同一篇的多种文件格式（JSON/Markdown/XML）不算跨篇证据。未报告项保留，不强行对齐。

## 5. 查询（≥3 条，实际执行）

每条 `queries.jsonl` 记录：

```json
{
  "id": "q1",
  "question": "...",
  "method": "node lookup by type=method / edge traversal / alignment inspection",
  "result_nodes": ["n2", "n5"],
  "result_edges": ["e1"],
  "evidence": [{"node_id": "n2", "quote": "...", "source_id": "...", "paragraph_id": "..."}],
  "unknown": [{"item": "...", "reason": "..."}],
  "note": "..."
}
```

**无结果也是合法结果**：`result_nodes/result_edges` 为空但 `unknown` 写清原因。查询必须是真实可执行的问题，不是复述题面。

## 6. 草稿文件格式（`/app/work/`，JSONL 一行一条）

- `nodes.jsonl`：`{id, type, name, surface?, source_id, paragraph_id, quote, evidence_strength, speaker, scope_note?, uncertainty?}`
- `edges.jsonl`：`{id, relation, source, target, source_id, paragraph_id, quote, evidence_strength, speaker, condition?, note?, uncertainty?}`
- `alignments.jsonl`：`{id, node_a, node_b, decision, basis?, source_id, paragraph_id, quote, note?}`
- `queries.jsonl`：见第 5 节
- `meta.json`：`{status, summary, uncertainty[], limitations[], pending_human[], change_log[]}`，并可按 `output_contract` 键名补对应字段值（脚本优先采用）

`id` 建议用稳定短名（`n1/n2/e1/e2/a1/q1`），增量更新时**保留既有 id**；新增用新 id；合并时在 `alignments.jsonl` 记录并可在 `meta.change_log` 写处置方式。重复运行结果一致依赖 id 稳定与脚本确定性（不重排、不随机）。

## 7. 不确定性类型（全词表）

| type | 含义 | 典型 `resolution` |
|-|-|-|
| `not_reported` | 值/条件未在材料中报告 | `keep_as_unknown` |
| `source_conflict` | 两处来源/段落不一致 | `keep_as_conflict` |
| `ambiguous_alignment` | 同名但无对齐依据 | `keep_separate` |
| `generic_term_only` | 通用方法/材料术语，非同一实例 | `keep_separate` |
| `linearized_formula` | 行内公式/上下标线性化 | `keep_as_unknown`（可对 `secondary-publisher.xml` 核对） |
| `page_unavailable` | 无 PDF 页码，仅 JATS 段落 ID | `keep_as_unknown` |
| `image_data_unavailable` | 无图像像素/补充附件/底层数据 | `keep_as_unknown` |
| `speaker_ambiguous` | 自述/转述不清 | `degrade_strength` |
| `low_evidence` | 仅间接/转引证据 | `degrade_strength` |

每条记录格式：`{id, type, scope（node/edge id 或 "global"）, detail, resolution}`。脚本自动补 `page_unavailable` 与 `image_data_unavailable` 两条全局项，其余由 Agent 在 `meta.json` 或 node/edge 的 `uncertainty` 中填写。

## 8. 限制类型（`limitations`）

与不确定性互补，记录**能力/输入边界**而非单个知识点的未知：`missing_file`（缺某输入文件）、`bad_jsonl_line`（坏行）、`parse_failure`、`no_pdf_pages`、`no_image_data`、`linearized_formula`、`no_visualization`、`cross_paper_numeric_synthesis`（跨篇数值对照被标注为合成而非事实）等。每条 `{id, type, detail}`，且**必须与 `status` 一致**（如 status 已降 `partial`，limitations 应有对应条目）。
