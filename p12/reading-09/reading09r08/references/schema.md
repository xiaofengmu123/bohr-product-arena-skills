# 图谱 Schema：实体、关系、对齐、查询与证据

本文件是 `scripts/main.py` 校验草稿时的**唯一口径**。Agent 按此写
`/app/work/` 下的 JSONL 草稿；`assemble` 逐行校验，违反即记入
`validation.errors`，`status` 降为 `partial`。所有字段只依赖 Python 标准库可
解析的 JSON。

## 1. 总体约定

- **每行一个对象**：`nodes.jsonl` / `edges.jsonl` / `alignments.jsonl` /
  `queries.jsonl` / `meta.jsonl` 都是 JSONL，逐行追加，坏行不崩溃。
- **`id` 全局唯一**：节点 `n1`、边 `e1`、对齐 `a1`、查询 `q1`；跨文件用同一
  `id` 空间（节点与边可同名前缀，但建议 `n*` / `e*` 区分）。
- **证据三件套**：每个实质 node/edge 必须有 `source_id` + `paragraph_id` +
  逐字 `quote`（`quote` ≤ 400 字符，经空白归一化后仍 ≤400）。
- **`source_id` 优先取 DOI**：从 `corpus-manifest.json` 读；根 DOI/标题/作者
  只属于第一篇（primary），不得套到第二篇（secondary）。
- **`paragraph_id` 是组织方 JATS 段落 ID**，不是 PDF 页码；本包无 PDF 页码，
  不得自造 `page 1` 之类定位。形似页码的字符串会触发警告。
- **逐字引文必须能回溯**：`assemble` 会把 `quote` 的空白归一化后到对应材料的
  段落里做子串匹配；找不到即报 `quote does not occur verbatim` 错误。

## 2. 节点 `nodes.jsonl`

| 字段 | 必填 | 取值/说明 |
|---|---|---|
| `id` | 是 | 唯一字符串，建议 `n1, n2, ...` |
| `type` | 是 | 六类之一：`researcher` / `material` / `method` / `task` / `metric` / `conclusion` |
| `name` | 是 | 原文表述，不做常识归一 |
| `surface` | 否 | 别名/缩写/大小写变体列表，如 `["XRD", "x-ray diffraction"]` |
| `source_id` | 是 | 独立论文标识（优先 DOI） |
| `paragraph_id` | 是 | JATS 段落 ID |
| `quote` | 是 | 逐字短引，≤400 字符，必须出现在该段落 |
| `evidence_strength` | 否 | `direct` / `indirect` / `cited` / `inferred` / `unknown`，默认 `direct` |
| `speaker` | 否 | `author_self` / `cited_other` / `unknown`，默认 `author_self` |
| `note` | 否 | 补充说明（线性化公式差异、缩写来源等） |

**只取原文真实出现的对象**，不凭常识补概念。他人工作（综述转述、文献引用）
标 `speaker=cited_other`、`evidence_strength=cited`。

示例：

```json
{"id": "n1", "type": "method", "name": "X-ray diffraction", "surface": ["XRD"],
 "source_id": "10.1000/primary", "paragraph_id": "p1",
 "quote": "X-ray diffraction (XRD) was performed", "evidence_strength": "direct",
 "speaker": "author_self"}
```

## 3. 边 `edges.jsonl`

| 字段 | 必填 | 取值/说明 |
|---|---|---|
| `id` | 是 | 唯一字符串，建议 `e1, e2, ...` |
| `source` | 是 | 起点节点 `id` |
| `target` | 是 | 终点节点 `id` |
| `relation` | 是 | `uses` / `compares` / `outperforms` / `supports` / `contradicts` / `other` |
| `source_id` | 是 | 该关系所在论文 |
| `paragraph_id` | 是 | JATS 段落 ID |
| `quote` | 是 | 逐字短引，≤400 字符 |
| `condition` | 否 | 适用条件（温度区间、样本、数据集等） |
| `evidence_strength` | 否 | 同上 |
| `speaker` | 否 | 同上 |
| `note` | 否 | `other` 关系必须写清含义 |

**方向编码在 `source -> target`**：如“论文 A 的方法 uses 材料 X”写成
`method -> material`。共现、综述转述、推测**不得**当直接关系；只能写原文有
动词证据的边。

## 4. 对齐 `alignments.jsonl`

| 字段 | 必填 | 取值/说明 |
|---|---|---|
| `id` | 是 | `a1, a2, ...` |
| `node_a` / `node_b` | 是 | 两个节点 `id` |
| `verdict` | 是 | `merge` / `keep_separate` / `unresolved` |
| `basis` | 否 | 判定依据（同标识、等价引文等） |
| `basis_quote` | 否 | 支撑 `basis` 的逐字片段 |
| `note` | 否 | 说明 |

硬规则：跨篇 `merge` 必须有**同标识或明确等价引文**；仅同名/同义通用术语
（`generic_term_only`）不得判 merge。不强迫每个别名都合并；同名无合并依据
判 `keep_separate` 并写 note。

## 5. 查询 `queries.jsonl`

| 字段 | 必填 | 取值/说明 |
|---|---|---|
| `id` | 是 | `q1, q2, ...` |
| `question` | 是 | 真实自然语言查询 |
| `method` | 否 | 执行方式（子图遍历/过滤条件） |
| `result_node_ids` | 否 | 结果子图节点 id 列表 |
| `result_edge_ids` | 否 | 结果子图边 id 列表 |
| `evidence` | 否 | 支撑结果的 locator/quote 列表 |
| `unknown` | 否 | 无法确定的部分，逐条写清 |
| `status` | 否 | `answered` / `no_result` / `partial` |

**至少 3 条实际执行的查询**；无结果也是合法结果，写清 `unknown`，不得编造。

## 6. 元信息 `meta.jsonl`

逐行对象可含：`summary`（字符串，后写覆盖）、`uncertainty` / `limitations` /
`pending_human` / `sources` / `change_log`（列表，逐行拼接），以及
`output_contract` 中其他标量字段（如自定义键）。`assemble` 会把契约字段逐键
回填：`graph` → 节点/边对象，`queries` / `alignments` → 数组，`summary` → 字符串，
未知键 → `null`。

## 7. 材料与源清单

- `corpus-manifest.json`：各篇 `source_id`（DOI）、作者、来源哈希、许可证。
- `primary-material.json` / `secondary-material.json`：两篇独立正文，段落结构
  可为对象列表（`paragraph_id` + `text`）或按段落 ID 键控的映射。
- `material.json`：两篇正文段落汇总索引，可作为回溯的补充来源。
- `secondary-publisher.xml`：线性化公式核对，仅当引文疑似公式差异时参考。
- 行内公式/上下标已线性化；无图像像素/补充附件/底层数据，不得推断其中数值。
- 相同通用方法/材料术语**不代表**两篇使用相同物理样品、模型实例、数据集或
  实验条件；只存在同篇多种文件格式不算跨篇证据。

## 8. 冲突与未报告项

- 未报告项：写 `unknown` 或 `not_reported`，不补全。
- 源内冲突：两边都记录并标 `source_conflict`，不静默择一。
- 跨篇数值/条件/样本：不合成一个结论；分别保留各自 `source_id`。
