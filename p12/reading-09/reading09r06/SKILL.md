---
name: evidence-first-literature-kg
description: 从多篇科研论文构建证据可回溯、跨篇对齐、可查询、可增量更新的文献知识图谱：先抽取逐字证据（locator+quote），再沉淀结构化中间表示（plan.json 与 kg_model.json），最后确定性地组装节点/边图谱并执行查询。当需要把一批论文转成可复核的节点/边图谱或对文献做结构化问答时使用。
version: 1.0.0
---

# 证据优先的文献知识图谱构建 Skill

## 1. 角色与适用场景

本 Skill 把“读论文”升级为“先取证、再建模、后出图”的可复核工作流。它在给定科研材料上抽取
**研究者、材料、方法、任务、指标、结论**六类实体及其关系，为每个关键结论保留
`source_id + paragraph_id + 逐字 quote` 证据，做跨篇别名/同名对齐，导出可读图谱文件，并
**实际执行**至少 3 条查询。四个硬要求：**抽得准、连得对、对得齐、查得到回得去**。

本版与“直接出图”方案的关键区别是引入**三层中间表示**（见第 8 节）：`plan.json` 记录抽取计划与
预算分配，`evidence_records.jsonl` 是逐字证据台账，`kg_model.json` 记录实体归一化与对齐决策；
图谱由 `kg_model.json` **确定性组装**，因此每一步都可独立复核、可回归、可增量更新。

适用：把一批论文（本题为两篇独立论文 primary + secondary）转成带证据的节点/边并回答查询。
不适用：一次性读单篇且不要求溯源；纯聊天问答；无材料时编造结论。

## 2. 输入契约

运行时输入位于 `/input`（默认，可用 `--input` 覆盖），**先扫描、不要假设文件名**：

- `/input/case.json` — 含 `case_id` 与 `output_contract`（题目答案字段契约）
- `/input/task.md` — 任务说明与边界
- `/input/corpus-manifest.json` — 各篇 DOI、作者、来源哈希、许可证（`source_id` 优先取 DOI）
- `/input/material.json` — 两篇正文段落汇总索引
- `/input/primary-material.json`、`/input/secondary-material.json` — 两篇独立论文正文
- 可选 `/input/secondary-publisher.xml`（线性化公式核对）、`resources.yaml`

关键边界（违反即错）：根 DOI/标题/作者只属于第一篇；两篇正文行内公式/上下标已**线性化**；
无 PDF 页码，位置一律用组织方 JATS 段落 ID；无图像像素/补充附件/底层数据，不得推断其中数值。
相同通用方法/材料术语不代表两篇使用相同物理样品、模型实例、数据集或实验条件。未报告项与源内
冲突必须保留，不得补全或静默择一。

## 3. 输出契约

最终产物写入 `/app/output/`（默认，可用 `--output` 覆盖），中间草稿放 `/app/work/`（默认，可用
`--work` 覆盖）。**必须**产出 `/app/output/result.json`，包含：

- `case_id`（原样保留输入标识）
- 题目 `output_contract` 的**全部字段**：从 `case.json` 读取后原样回填，未知给 `null`/`[]`，
  不改名、不删未知键（`init` 已按契约键生成骨架）
- 额外固定字段：`status`（`ok | partial | insufficient_evidence | input_error`）、`sources`、
  `uncertainty`、`pending_human`、`change_log`、`validation`、`runtime`
- 主产物：`graph`（nodes + edges）、`alignments`、`queries`、`summary`

同时导出可打开、可编辑、可复现的文件：`graph.json`、`graph.csv`、`graph.graphml`、
`evidence_cards.jsonl`、`report.md`，以及中间表示 `plan.json`、`kg_model.json`。
**先写合法 partial，再做分析**：任何中途异常都不得留下不完整的主产物。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

**铁律：运行后 3 分钟内必须落盘一版合法 result 骨架，之后只做增量改进。**

| 阶段 | 时间 | 请求 | 动作与输入→输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | 0–2 | 运行 `python3 -B scripts/main.py init`；扫描 `/input`，读 `case.json` 得 `case_id` 与契约键，写出 `result.json`（`status=in_progress`）、`state.json`、`plan.json` 骨架。**不依赖读完论文** |
| 1 取证 | 3–8 min | 6–14 | 读 `task.md`+`corpus-manifest.json`+`material.json`；补全 `plan.json`（阅读清单、实体/关系目标、查询种子）；按需读两篇正文段落，逐条追加 `evidence_records.jsonl`（每条带 locator + 逐字 quote） |
| 2 建模 | 8–13 min | 30–45 | 做实体归一化与跨篇对齐，写 `kg_model.json`（canonical entities + validated relations + alignment_decisions + conflicts/unresolved）；构造并**实际执行** ≥3 条查询写 `queries.jsonl` |
| 3 校验导出 | 13–14.5 min | 2–5 | `python3 -B scripts/main.py check` 看问题→修正（引文、段落 ID、跨篇 merge 依据）→ `assemble` 导出全部产物 |
| 4 自检 | 14.5–15 min | 0–2 | 跑第 9 节清单，未勾选项写入 `limitations`；`finalize` 收尾 |

增量原则：每取到一条证据就**立即追加**到 `evidence_records.jsonl`；`kg_model.json` 可先写
最小合法版再补充；`assemble` 可反复调用、幂等重跑，图内容确定、仅时间戳变化。

## 5. 抽取、关系、对齐与查询口径

详见 `references/schema.md`，此处只列必须遵守的硬规则：

1. **实体只取原文真实出现对象**，不凭常识补概念；`name` 用原文表述，`surface` 保留别名/缩写/
   大小写变体。
2. **关系只建原文有证据的边**：`uses/compares/outperforms/supports/contradicts`
   五种（+`other` 须写 note），方向由 `source->target` 编码；共现、综述转述、推测不得当直接
   证据；他人工作标 `speaker=cited_other`、`evidence_strength=cited`。
3. **每个实质 node/edge 都带独立 `source_id` + `paragraph_id` + 逐字短引（≤400 字符）**；
   `paragraph_id` 是 JATS 段落 ID，禁止写 PDF 页码（脚本会拦截）。
4. **跨篇对齐逐对判定** `merge/keep_separate/unresolved` 并给 `basis`；跨篇 `merge` 必须有同
   标识或明确等价引文，`generic_term_only` 不得合并。
5. **≥3 条实际执行的查询**：`question`+`method`+`params`，结果子图由脚本在组装后的图上
   **真实计算**，再补 `evidence` 与 `unknown`；无结果也是合法结果，写清 `unknown`。

## 6. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py --help       # 查看参数与子命令
python3 -B scripts/main.py init         # 扫描输入，落盘 result 骨架 + plan.json 骨架
python3 -B scripts/main.py check        # 只校验草稿，不写盘
python3 -B scripts/main.py assemble     # 校验 + 组装 + 执行查询 + 导出全部产物
python3 -B scripts/main.py finalize     # 同上并打印自检结论
python3 -B scripts/selftest.py          # 空输入/缺 paper/坏 JSON/重复运行四项回归
```

`scripts/core_impl.py`（加载/词表/引文回溯/组装/查询/导出）被 `main.py` 与 `selftest.py`
导入，不单独调用。草稿文件格式见 `references/schema.md` 第 6 节。

## 7. 自检清单（逐条勾选，对应评分维度）

- [ ] 两个来源的节点都在同一图中，各带独立 `source_id`
- [ ] 每个实质 node/edge 有 `source_id`+`paragraph_id`+逐字 `quote`
- [ ] 六类实体均只取原文对象；关系类型/方向/条件与原文一致，转述未当直接证据
- [ ] ≥3 条实际执行查询，各有结果子图 + 证据 + `unknown`
- [ ] 跨篇对齐逐对判定，`generic_term_only` 未判 merge；未合成不同论文的条件/样本/数值
- [ ] `evidence_records.jsonl` 每条引文通过逐字回溯；`kg_model.json` 引用可解析
- [ ] `assemble` 后 `ERRORS=0`（无引文回溯失败、无页码式段落 ID、无坏 JSONL）
- [ ] `graph.json`/`graph.csv`/`graph.graphml` 可打开；空输入/缺 paper/坏 JSON 三种情况
  各跑一次均退出码 0 且产出合法 `result.json`
- [ ] 重复运行结果一致；异常写入 `validation.errors`/`limitations`，无编造

完整版见 `references/checklist.md`。

## 8. 中间表示与可复核（本版核心设计）

图谱不是直接手写的，而是从三层中间表示**确定性组装**，使“抽得准、对得齐”可被独立复核：

1. **plan.json（计划层）**：记录已发现的输入文件、语料清单、阅读段落清单、实体/关系目标、
   查询种子、预算分配与检查点。复核者据此判断 Agent 是否按计划、按预算工作，而非事后拼凑。
2. **evidence_records.jsonl（证据层）**：抽取时的逐字证据台账，每条含
   `id + kind + source_id + paragraph_id + quote + speaker + strength`；它是所有下游结论的
   唯一事实来源，任何 node/edge/alignment 都通过 `evidence_ids` 回指这里。
3. **kg_model.json（模型层，即 figure_model）**：记录实体候选归一化、canonical entities、
   validated relations、`alignment_decisions`（merge/keep_separate/unresolved + basis）、
   `conflicts` 与 `unresolved`。所有跨篇合并决策在组装前就可见、可反驳。

`assemble` 只读取 `kg_model.json` 生成图，不做任何二次推断；因此同输入重复运行结果一致，
新论文加入时既有节点 ID 与证据编号保持不变，只需追加新候选与对齐决策即可增量更新。

## 9. 降级策略

缺材料 → `status=insufficient_evidence`、`graph=[]`、`limitations` 写明缺口，不编造节点/数值；
坏 JSON/坏编码 → 坏行记入 `validation.bad_jsonl_lines`，其余继续，status 降 `partial`；
段落 ID 缺失或引文回溯失败 → 回原文重取，仍无法确认则标 `unknown`/降证据强度；跨篇同名无合并
依据 → `keep_separate` 并写 note；无可视化软件 → 不影响，GraphML/CSV 为纯文本，`limitations`
标注未可视化；写盘失败 → 至少保留 `init` 骨架（合法 partial），异常写 `change_log`，进程不
崩溃。**严禁编造评测分数、运行结果或科学数据。**
