---
name: literature-knowledge-graph
description: 从两篇独立科研论文构建带证据绑定、跨篇对齐、可查询、可增量更新的文献知识图谱：抽取六类实体与关系、逐字溯源、导出可读图文件并回答至少 3 条查询。当需要把一批论文转成可复核的节点/边图谱或对文献做结构化问答时使用。
version: 1.1.0
---

# 文献知识图谱构建 Skill（鲁棒性变体）

## 1. 角色与适用场景

本 Skill 把“读论文”升级为“构建可复核的知识图谱”。它在给定科研材料上抽取
**研究者、材料、方法、任务、指标、结论**六类实体及其关系，把每个节点与每条边
绑定回原文的 `source_id + paragraph_id + 逐字引文`，做跨篇别名/同名对齐，导出
可读图文件，并实际执行至少 3 条查询。四个硬要求：**抽得准、连得对、对得齐、
查得到回得去**。

适用：把一批论文（本题为两篇独立论文 primary + secondary）转成带证据的节点/边并
回答查询。不适用：单篇阅读不要求溯源；纯聊天问答；无材料时编造结论。

本变体在完整性的基础上强化**鲁棒性**：空输入、坏 JSON、缺参数、超大文件一律
优雅降级、退出码 0、不崩溃、不编造。

## 2. 输入契约

运行时输入位于 `/input`（默认，可用 `--input` 覆盖），**先扫描、不假设文件名**：

- `/input/case.json` — 含 `case_id` 与 `output_contract`（答案字段契约）
- `/input/task.md` — 任务说明与边界
- `/input/corpus-manifest.json` — 各篇 DOI、作者、来源哈希、许可证（`source_id` 优先取 DOI）
- `/input/material.json` — 两篇正文段落汇总索引
- `/input/primary-material.json`、`/input/secondary-material.json` — 两篇独立论文正文
- 可选 `/input/secondary-publisher.xml`（线性化公式核对）、`resources.yaml`

关键边界（违反即错）：根 DOI/标题/作者只属于第一篇；两篇正文行内公式/上下标已
线性化；无 PDF 页码，位置一律用组织方 JATS 段落 ID；无图像像素/补充附件/底层
数据，不得推断其中数值。相同通用方法/材料术语不代表两篇使用相同物理样品、模型
实例、数据集或实验条件。未报告项与源内冲突必须保留，不得补全或静默择一。

## 3. 输出契约

最终产物写入 `/app/output/`（默认，可用 `--output` 覆盖），中间草稿放 `/app/work/`
（默认，可用 `--work` 覆盖）。**必须**产出 `/app/output/result.json`，包含：

- `case_id`（原样保留输入标识）
- 题目 `output_contract` 的**全部字段**：从 `case.json` 读取后原样回填，未知给
  `null`/`[]`，不改名、不删未知键（`init` 已按契约键生成骨架）
- 固定字段：`status`（`ok | partial | insufficient_evidence | input_error`）、
  `sources`、`uncertainty`、`limitations`、`pending_human`、`change_log`、
  `validation`、`runtime`
- 主产物：`graph`（nodes + edges）、`alignments`、`queries`、`summary`

同时导出可打开、可编辑、可复现的图文件：`graph.json`、`graph.csv`、
`graph_edges.csv`、`graph.graphml`、`evidence_cards.jsonl`、`report.md`。
**先写合法 partial，再做分析**：`init` 立即落盘骨架，任何中途异常都不留不完整主产物。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

**铁律：运行后 3 分钟内必须落盘一版合法 result 骨架，之后只做增量改进。**

| 阶段 | 时间 | 请求 | 动作与输入→输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | 0–2 | 运行 `python3 -B scripts/main.py init`；扫描 `/input`，读 `case.json` 得 `case_id` 与契约键，写出 `result.json`（status=`in_progress`）与 `state.json`。**不依赖读完论文** |
| 1 建图 | 3–6 min | 4–10 | 读 `task.md`+`corpus-manifest.json`+`material.json`，按 `references/schema.md` 定口径；按需读两篇正文，逐条追加 node/edge 到 `nodes.jsonl`/`edges.jsonl` |
| 2 对齐与查询 | 6–11 min | 20–40 | 跨篇对齐写 `alignments.jsonl`；构造并**实际执行** ≥3 条查询写 `queries.jsonl`；填 `meta.json`（summary/uncertainty/limitations 及契约额外字段） |
| 3 校验导出 | 11–14 min | 2–5 | `python3 -B scripts/main.py check` 看问题→修正→ `assemble` 导出全部产物 |
| 4 自检 | 14–15 min | 0–2 | 跑第 6 节清单；未勾选项写入 `limitations`；`finalize` 收尾 |

增量原则：每完成一条证据卡就**立即追加**到对应 JSONL；`assemble` 可反复调用、
幂等重跑，图内容确定、仅时间戳变化。

## 5. 抽取、关系、对齐与查询口径

详见 `references/schema.md`，此处只列硬规则：

1. **实体只取原文真实出现对象**，不凭常识补概念；`name` 用原文表述，`surface`
   保留别名/缩写/大小写变体。
2. **关系只建原文有证据的边**：`uses/compares/outperforms/supports/contradicts`
   五种（+`other` 须写 note），方向由 `source->target` 编码；共现、综述转述、
   推测不得当直接证据；他人工作标 `speaker=cited_other`、`evidence_strength=cited`。
3. **每个实质 node/edge 都带独立 `source_id` + `paragraph_id` + 逐字短引（≤400 字符）**；
   `paragraph_id` 是 JATS 段落 ID，禁止写 PDF 页码（脚本会拦截）。
4. **跨篇对齐逐对判定** `merge/keep_separate/unresolved` 并给 `basis`；跨篇
   `merge` 必须有同标识或明确等价引文，`generic_term_only` 不得合并。
5. **≥3 条实际执行的查询**：`question`+`method`+结果子图+`evidence`+`unknown`；
   无结果也是合法结果，写清 `unknown`。

## 6. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py --help       # 查看参数与子命令
python3 -B scripts/main.py init         # 骨架落盘
python3 -B scripts/main.py check        # 只校验草稿，不写盘
python3 -B scripts/main.py assemble     # 校验 + 导出全部产物
python3 -B scripts/main.py finalize     # 同上并打印自检结论
python3 -B scripts/selftest.py          # 鲁棒性自检（空输入/坏JSON/坏JSONL/超大/重复运行）
```

`scripts/core.py`（发现/容错读取/校验）与 `scripts/export.py`（导出）被 `main.py`
导入，不单独调用。草稿文件格式见 `references/schema.md` 第 6 节。

## 7. 自检清单（逐条勾选，对应评分维度）

- [ ] 两个来源的节点都在同一图中，各带独立 `source_id`
- [ ] 每个实质 node/edge 有 `source_id`+`paragraph_id`+逐字 `quote`
- [ ] 六类实体均只取原文对象；关系类型/方向/条件与原文一致，转述未当直接证据
- [ ] ≥3 条实际执行查询，各有结果子图 + 证据 + `unknown`
- [ ] 跨篇对齐逐对判定，`generic_term_only` 未判 merge；未合成不同论文的条件/样本/数值
- [ ] `assemble` 后 `ERRORS=0`（无引文回溯失败、无页码式段落 ID、无坏 JSONL）
- [ ] `graph.json`/`graph.csv`/`graph.graphml` 可打开；`selftest.py` 全部通过
- [ ] 重复运行结果一致；异常写入 `validation`/`limitations`，无编造

完整版见 `references/checklist.md`。

## 8. 降级策略

缺材料 → `status=insufficient_evidence`、`graph=[]`、`limitations` 写明缺口，不编造
节点/数值；坏 JSON/坏编码 → 记录并继续，status 降 `partial`/`input_error`；坏
JSONL 行 → 记入 `validation.bad_jsonl_lines`，其余继续，status 降 `partial`；超大
文件 → 跳过并写 `limitations`；段落 ID 缺失或引文回溯失败 → 回原文重取，仍无法
确认则标 `unknown`/降证据强度；跨篇同名无合并依据 → `keep_separate` 并写 note；
无可视化软件 → 不影响，GraphML/CSV 为纯文本；写盘失败 → 至少保留 `init` 骨架
（合法 partial），异常写 `change_log`，进程退出码 0。**严禁编造评测分数、运行结果
或科学数据。**
