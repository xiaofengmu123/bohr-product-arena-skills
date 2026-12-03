---
name: literature-knowledge-graph
description: 从多篇科研论文构建带证据绑定、跨篇对齐、可查询、可增量更新的文献知识图谱：抽取研究者/材料/方法/任务/指标/结论六类实体与关系、逐字溯源、显式记录不确定性与降级路径、导出可读图文件并回答查询。当需要把一批论文转化为可复核的节点/边图谱或对文献做结构化问答时使用。
version: 2.0.0
---

# 文献知识图谱构建 Skill（降级与不确定性强化版）

## 1. 角色与适用场景

本 Skill 把"读论文"升级为"构建可复核的知识图谱"。它在给定科研材料上抽取六类实体及关系，把每个节点、每条边绑定回原文 `source_id + paragraph_id + 逐字引文`，做跨篇别名/同名对齐，导出可读图文件，并**实际执行**至少 3 条查询。四条硬标准：**抽得准、连得对、对得齐、查得到回得去**。本版相比基础方案，强化了**不确定性与降级路径的显式化**：未报告、源内冲突、无合并依据、缺数据等一律写成结构化字段，绝不编造。

适用：把两篇独立论文（primary + secondary）转为带证据的节点/边并回答查询。不适用：单篇不要求溯源、纯聊天问答、无材料时补造结论。

## 2. 输入契约（先扫描，再假设）

运行时输入在 `/input`（`--input` 可覆盖）。**先扫描目录，不假设文件名**：

- `/input/case.json` — `case_id` 与 `output_contract`（答案字段契约）
- `/input/task.md` — 任务说明与边界
- `/input/corpus-manifest.json` — 各篇 DOI、作者、来源哈希、许可证（`source_id` 优先取 DOI）
- `/input/material.json` — 两篇正文段落汇总索引
- `/input/primary-material.json`、`/input/secondary-material.json` — 两篇独立论文正文
- 可选 `/input/secondary-publisher.xml`（线性化公式核对）、`resources.yaml`

关键边界（违反即错）：根 DOI/标题/作者只属于第一篇；正文行内公式/上下标已**线性化**；无 PDF 页码，位置一律用组织方 JATS 段落 ID；无图像像素/补充附件/底层数据，不得推断其中数值。相同通用方法/材料术语不代表两篇使用相同物理样品、模型实例、数据集或实验条件。未报告项与源内冲突必须保留，不得补全或静默择一。

## 3. 输出契约

最终产物写入 `/app/output/`（`--output` 可覆盖），中间草稿放 `/app/work/`（`--work` 可覆盖）。**必须**产出 `/app/output/result.json`：

- `case_id`（原样保留输入标识）
- 题目 `output_contract` 的**全部字段**：脚本从 `case.json` 读取后原样回填，不改名、不删未知键；未知给 `null`/`[]`
- 额外固定字段：`status`（`ok | partial | insufficient_evidence | input_error`）、`sources`、`uncertainty`、`limitations`、`pending_human`、`change_log`、`validation`、`artifacts`、`runtime`
- 主产物：`graph`（nodes + edges）、`alignments`、`queries`、`summary`

同时导出可打开、可编辑、可复现的图文件：`graph.json`、`graph.csv`、`graph.graphml`、`evidence_cards.jsonl`、`report.md`。**先写合法 partial 骨架，再做分析**：任何中途异常都不得留下不完整主产物。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

**铁律：运行后 3 分钟内必须落盘一版合法 result 骨架，之后只做增量改进。**

| 阶段 | 时间 | 请求 | 动作与输入→输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | 0–2 | `python3 -B scripts/main.py init`；扫描 `/input`，读 `case.json` 得到 `case_id` 与契约键，写出 `result.json`（`status=in_progress`）与 `state.json`。**不依赖读完论文** |
| 1 建图 | 3–6 min | 4–10 | 读 `task.md`+`corpus-manifest.json`+`material.json`，按 `references/schema.md` 定口径；按需读两篇正文，逐条追加 `nodes.jsonl`/`edges.jsonl` |
| 2 对齐与查询 | 6–11 min | 20–40 | 跨篇对齐写 `alignments.jsonl`；构造并**实际执行** ≥3 条查询写 `queries.jsonl`；填 `meta.json`（含 `output_contract` 各字段值、`summary`、`uncertainty`、`limitations`、`pending_human`） |
| 3 校验导出 | 11–14 min | 2–5 | `check` 看问题→修正（引文、段落 ID、跨篇 merge 依据）→ `assemble` 导出全部产物 |
| 4 自检 | 14–15 min | 0–2 | 跑第 7 节清单，未勾选项写入 `limitations`；`finalize` 收尾 |

增量原则：每完成一张证据卡就**立即追加**到对应 JSONL；`assemble` 可反复调用、幂等重跑，图内容确定、仅时间戳变化。

## 5. 抽取、关系、对齐与查询口径

详见 `references/schema.md`。硬规则：实体只取原文真实对象；关系只建原文有证据的边（`uses/compares/outperforms/supports/contradicts`，`other` 须写 note）；每个实质 node/edge 带独立 `source_id + paragraph_id + 逐字短引（≤400 字符）`；`paragraph_id` 是 JATS 段落 ID，禁写 PDF 页码；跨篇对齐逐对判定 `merge/keep_separate/unresolved` 并给 `basis`，`generic_term_only` 不得合并；≥3 条实际执行的查询。

## 6. 不确定性显式化（本版核心）

每个实质 node/edge 可选 `uncertainty` 列表；`meta.json` 全局 `uncertainty` 用以下类型（全词表见 `references/schema.md`）：`not_reported`（未报告）、`source_conflict`（源内/跨源冲突）、`ambiguous_alignment`（对齐无依据）、`generic_term_only`（同名通用术语非同一实例）、`linearized_formula`（公式线性化）、`page_unavailable`（无 PDF 页码）、`image_data_unavailable`（无图像/底层数据）、`speaker_ambiguous`（自述/转述不清）、`low_evidence`（仅间接/转引）。每条含 `id/type/scope/detail/resolution`，`resolution ∈ {keep_as_unknown, keep_separate, degrade_strength, keep_as_conflict}`。脚本自动补 `page_unavailable`、`image_data_unavailable` 两条全局项。

## 7. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py --help       # 查看参数与子命令
python3 -B scripts/main.py init         # 骨架落盘（前 3 分钟）
python3 -B scripts/main.py check        # 只校验草稿，不写盘
python3 -B scripts/main.py assemble     # 校验 + 导出全部产物
python3 -B scripts/main.py finalize     # 同上并打印自检结论
python3 -B scripts/selftest.py          # 本地自检（空/缺纸/坏JSON/正常/坏引文）
```

`scripts/core_impl.py` 被 `main.py` 导入，不单独调用。草稿文件格式见 `references/schema.md` 第 6 节。

## 8. 自检清单（逐条勾选，对应评分维度）

- [ ] 两个来源的节点都在同一图中，各带独立 `source_id`
- [ ] 每个实质 node/edge 有 `source_id + paragraph_id + 逐字 quote`
- [ ] 六类实体均只取原文对象；关系类型/方向/条件与原文一致，转述未当直接证据
- [ ] ≥3 条实际执行查询，各有结果子图 + 证据 + `unknown`
- [ ] 跨篇对齐逐对判定，`generic_term_only` 未判 merge；未合成不同论文的条件/样本/数值
- [ ] `assemble` 后 `ERRORS=0`（无引文回溯失败、无页码式段落 ID、无坏 JSONL）
- [ ] `graph.json`/`graph.csv`/`graph.graphml` 可打开；空输入/缺 paper/坏 JSON 三种情况各跑一次均退出码 0 且产出合法 `result.json`
- [ ] 重复运行结果一致；异常写入 `validation.errors`/`limitations`，无编造
- [ ] `uncertainty`/`limitations` 已显式化：未报告、冲突、无合并依据逐条列出

完整版见 `references/checklist.md`。

## 9. 降级策略

缺材料 → `status=insufficient_evidence`、`graph` 空数组、`limitations` 写明缺口，不编造节点/数值；坏 JSON/坏编码 → 坏行记入 `validation.bad_jsonl_lines`，其余继续，status 降 `partial`；段落 ID 缺失或引文回溯失败 → 回原文重取，仍无法确认标 `unknown` 并降证据强度；跨篇同名无合并依据 → `keep_separate` 并写 note；无可视化软件 → 不影响，GraphML/CSV 为纯文本，`limitations` 标注未可视化；写盘失败 → 至少保留 `init` 骨架（合法 partial），异常写 `change_log`，进程不崩溃。**严禁编造评测分数、运行结果或科学数据。**

## 10. 最小调用示例（示意，非正式案例结果）

```bash
python3 -B scripts/main.py init
# Agent 读 /input 后逐条追加（示意一行）：
# {"id":"n1","type":"method","name":"X-ray diffraction","source_id":"10.xxxx/yyy","paragraph_id":"p2","quote":"...","evidence_strength":"direct","speaker":"author_self"}
python3 -B scripts/main.py check
python3 -B scripts/main.py assemble
python3 -B scripts/main.py finalize
```

示意输出（`assemble` 打印，数值仅为示意）：`assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3 ERRORS=0 WARNINGS=0 bad_jsonl=0`。
