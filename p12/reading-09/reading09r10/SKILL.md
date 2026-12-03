---
name: provenance-ledger-graph
description: 从多篇科研论文构建带证据绑定、跨篇对齐、可查询、可增量更新的文献知识图谱。采用追加式账本（append-only ledger）作为唯一中间表示，三段校验（语法→溯源→语义）后确定性导出可复核的节点/边图、对齐、查询与可读图文件。当需要把一批论文转成逐字可回溯的知识图谱或对文献做结构化问答时使用。
version: 1.0.0
---

# 文献知识图谱构建 Skill（溯源账本版）

## 1. 角色与适用场景

本 Skill 把“读论文”升级为“构建可复核的知识图谱”。给定科研材料，抽取
**研究者、材料、方法、任务、指标、结论**六类实体及其关系，把每个节点和每条边绑定到
原文的 `source_id + paragraph_id + 逐字引文`，做跨篇别名/同名对齐，导出可读图文件，
并**实际执行**至少 3 条查询。四个硬要求：**抽得准、连得对、对得齐、查得到回得去**。

架构上与“多份 JSONL 草稿 + main/export 二段式”不同：本包用**单一追加式账本**作为唯一
中间表示，`assemble` 按固定顺序做**三段校验**（语法 → 溯源 → 语义）再确定性推导最终图。
追加同 `(op, id)` 新行即覆盖，旧行保留作审计，天然支持增量更新与重复运行一致。

适用：把一批论文（本题为两篇独立论文 primary + secondary）转成带证据的节点/边并回答
查询。不适用：一次性读单篇不求溯源；纯聊天问答；无材料时编造结论。

## 2. 输入契约

运行时输入位于 `/input`（默认，可用 `--input` 覆盖），**先扫描、不假设文件名**：

- `/input/case.json` — 含 `case_id` 与 `output_contract`（答案字段契约）
- `/input/task.md` — 任务说明与边界
- `/input/corpus-manifest.json` — 各篇 DOI、作者、来源哈希、许可证（`source_id` 优先取 DOI）
- `/input/material.json` — 两篇正文段落汇总索引
- `/input/primary-material.json`、`/input/secondary-material.json` — 两篇独立论文正文
- 可选 `/input/secondary-publisher.xml`（线性化公式核对）

关键边界（违反即错）：根 DOI/标题/作者只属于第一篇；两篇行内公式/上下标已**线性化**；
无 PDF 页码，位置一律用组织方 JATS 段落 ID；无图像像素/补充附件/底层数据，不得推断其中
数值。相同通用方法/材料术语不代表两篇使用相同物理样品、模型实例、数据集或实验条件。
未报告项与源内冲突必须保留，不得补全或静默择一。

## 3. 输出契约

最终产物写入 `/app/output/`（默认，可用 `--output` 覆盖），中间账本放 `/app/work/`
（默认，可用 `--work` 覆盖）。**必须**产出 `/app/output/result.json`，包含：

- `case_id`（原样保留输入标识）
- 题目 `output_contract` 的**全部字段**：从 `case.json` 读取后原样回填，未知给
  `null`/`[]`，不改名、不删未知键（`init` 已按契约键生成骨架）
- 额外固定字段：`status`（`ok | partial | insufficient_evidence | input_error`）、
  `sources`、`uncertainty`、`limitations`、`pending_human`、`change_log`、`validation`
- 主产物：`graph`（nodes + edges）、`queries`、`alignments`、`summary`

同时导出可打开、可编辑、可复现的图文件：`graph.json`、`graph.graphml`、
`graph_nodes.csv`、`graph_edges.csv`、`evidence_cards.jsonl`、`report.md`。
**先写合法 partial，再做分析**：任何中途异常都不得留下不完整主产物。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

**铁律：运行后 3 分钟内必须落盘一版合法 result 骨架，之后只做增量改进。**

| 阶段 | 时间 | 请求 | 动作与输入→输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | 0–2 | 运行 `python3 -B scripts/main.py init`；扫描 `/input`，读 `case.json` 得到 `case_id` 与契约键，写 `result.json`（`status=in_progress`）与 `state.json`。**这步不依赖读完论文** |
| 1 建图 | 3–6 min | 4–10 | 读 `task.md` + `corpus-manifest.json` + `material.json`，按 `references/schema.md` 定口径；按需读两篇正文，逐条把 entity/relation 追加到 `/app/work/ledger.jsonl` |
| 2 对齐与查询 | 6–11 min | 20–40 | 做跨篇对齐追加 alignment 记录；构造并**实际执行** ≥3 条查询追加 query 记录；追加 meta（含 output_contract 其余字段与 summary/uncertainty） |
| 3 校验导出 | 11–14 min | 2–5 | `python3 -B scripts/main.py check` 看问题→修正（引文、段落 ID、merge 依据）→ `assemble` 导出全部产物 |
| 4 自检 | 14–15 min | 0–2 | 跑第 7 节清单，未勾选项写入 `limitations`；`finalize` 收尾 |

增量原则：每完成一条证据就**立即追加**到账本；`assemble` 可反复调用、幂等重跑，图内容
确定，仅时间戳变化。同 `(op, id)` 追加新行即覆盖旧行，覆盖事件写入 `change_log`。

## 5. 抽取、关系、对齐与查询口径

详见 `references/schema.md`，此处只列硬规则：

1. **实体只取原文真实出现对象**，不凭常识补概念；`name` 用原文表述，`aliases` 保留
   缩写/大小写变体。
2. **关系只建原文有证据的边**：`uses/compares/outperforms/supports/contradicts`
   五种（+`other` 须写 note），方向由 `source->target` 编码；共现、综述转述、推测不得当
   直接证据；他人工作标 `speaker=cited_other`、`evidence_strength=cited`。
3. **每个实质 node/edge 都带独立 `source_id` + `paragraph_id` + 逐字短引（≤400 字符）**；
   `paragraph_id` 是 JATS 段落 ID，禁止写 PDF 页码（脚本会拦截）。
4. **跨篇对齐逐对判定** `merge/keep_separate/unresolved` 并给 `basis`；跨篇 `merge` 必须
   有同标识或明确等价引文，`generic_term_only` 不得合并。
5. **≥3 条实际执行的查询**：`question`+`method`+结果子图+`evidence`+`unknown`；无结果
   也是合法结果，写清 `unknown`。

## 6. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py --help       # 查看参数与子命令
python3 -B scripts/main.py init         # 骨架落盘（3 分钟内）
python3 -B scripts/main.py check        # 只校验账本，不写盘
python3 -B scripts/main.py assemble     # 校验 + 推导 + 导出全部产物
python3 -B scripts/main.py finalize     # 同上并打印自检结论
python3 -B scripts/selftest.py          # 提交前自检（退出码 0 为通过）
```

`core_impl.py`（账本/词表/三段校验/溯源/导出）由 `main.py` 导入，不单独调用。
账本字段与最终产物结构见 `references/schema.md` 第 1–3 节。

## 7. 自检清单（逐条勾选，对应评分维度）

- [ ] 两个来源的节点都在同一图中，各带独立 `source_id`
- [ ] 每个实质 node/edge 有 `source_id`+`paragraph_id`+逐字 `quote`
- [ ] 六类实体均只取原文对象；关系类型/方向/条件与原文一致，转述未当直接证据
- [ ] ≥3 条实际执行查询，各有结果子图 + 证据 + `unknown`
- [ ] 跨篇对齐逐对判定，`generic_term_only` 未判 merge；未合成不同论文的条件/样本/数值
- [ ] `assemble` 后无引文回溯失败、无页码式段落 ID、无坏 JSONL（`errors=0`）
- [ ] `graph.json`/`graph.graphml`/CSV 可打开；空输入/缺 paper/坏 JSON 三种情况各跑一次
      均退出码 0 且产出合法 `result.json`
- [ ] 重复运行结果一致；异常写入 `validation.errors`/`limitations`，无编造

完整版见 `references/checklist.md`。

## 8. 降级策略

缺材料 → `status=insufficient_evidence`、`graph=[]`、`limitations` 写明缺口，不编造节点/
数值；坏 JSON/坏编码 → 坏行记入 `validation.bad_jsonl_lines`，其余继续，status 降
`partial`；段落 ID 缺失或引文回溯失败 → 回原文重取，仍无法确认则标 `unknown`/降证据强度；
跨篇同名无合并依据 → `keep_separate` 并写 note；无可视化软件 → 不影响，GraphML/CSV 为纯
文本，`limitations` 标注未可视化；写盘失败 → 至少保留 `init` 骨架（合法 partial），异常写
`change_log`，进程不崩溃。**严禁编造评测分数、运行结果或科学数据。**
