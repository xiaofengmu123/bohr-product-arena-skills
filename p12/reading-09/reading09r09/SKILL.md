---
name: literature-graph-builder
description: 把多篇科研论文构建为带证据绑定、跨篇对齐、可查询的文献知识图谱：抽取研究者/材料/方法/任务/指标/结论六类实体与 uses/compares/outperforms/supports/contradicts 五类关系，逐字溯源，导出可读图文件并执行查询。当需要把一批论文转成可复核的节点/边图谱或做文献结构化问答时使用。
version: 1.1.0
---

# 文献知识图谱构建 Skill

## 1. 角色与适用场景

把多篇论文（本题为 primary + secondary 两篇独立论文）转成**同一张**带证据的图谱。四件硬事：抽得准、连得对、对得齐、查得到回得去。
适用：一批论文 → 节点/边 + 逐字证据 + 跨篇对齐 + 可执行查询。不适用：单篇不求溯源、纯聊天问答、无材料时编造结论。

## 2. 输入契约（先扫描，不假设文件名）

运行时输入在 `/input`（`--input` 覆盖）。务必先扫描，再按需读取：

- `case.json`：`case_id` 与 `output_contract`（答案字段契约，**全部原样回填**）
- `task.md`：任务说明与边界
- `corpus-manifest.json`：各篇 DOI、作者、来源哈希、许可证（`source_id` 优先取 DOI）
- `material.json`：两篇正文段落汇总索引
- `primary-material.json` / `secondary-material.json`：两篇独立正文；可选 `secondary-publisher.xml` 供公式线性化核对

边界（违反即错）：根 DOI/标题/作者只属第一篇；行内公式/上下标已线性化；**无 PDF 页码**，位置只用 JATS 段落 ID；无图像像素/底层数据；相同通用术语不代表同一样品/模型实例/数据集。未报告与源内冲突必须保留，不得补全或静默择一。

## 3. 输出契约

产物写 `/app/output/`（`--output` 覆盖），草稿在 `/app/work/`（`--work` 覆盖）。**必须**产出 `result.json`，含：

- `case_id`（原样保留）
- `output_contract` 的**全部字段**：缺值 `null`/`[]`，不改名、不删未知键
- 固定字段：`status`（`ok | partial | insufficient_evidence | input_error`）、`sources`、`uncertainty`、`pending_human`、`limitations`、`change_log`、`validation`
- 主产物 `graph`（nodes+edges）、`alignments`、`queries`、`summary`

另导出可打开/可编辑/可复现文件：`graph.json`、`graph.csv`、`graph.nodes.csv`、`graph.graphml`、`evidence_cards.jsonl`、`report.md`。**先写合法 partial 再做分析**：任何中途异常都不得留下不完整主产物。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

**铁律：运行后 3 分钟内必须 `init` 落盘一版合法 result 骨架，此后只做增量改进。**

| 阶段 | 预算 | 动作 |
|-|-|-|
| 0 骨架 | 0–3 min | `python3 -B scripts/main.py init`：扫描 `/input`、读 `case_id` 与契约键、写 result 骨架与 state.json（**不依赖读完论文**） |
| 1 建图 | 3–6 min | 读 task+manifest+material.json，按 `references/schema.md` 定口径，按需读两篇正文段落，逐条追加 `nodes.jsonl`/`edges.jsonl` |
| 2 对齐+查询 | 6–11 min | 逐对写 `alignments.jsonl`；构造并**实际执行** ≥3 条查询写 `queries.jsonl`；填 `meta.json` |
| 3 校验导出 | 11–14 min | `check` 看问题 → 修正 → `assemble` 导出全部产物 |
| 4 自检 | 14–15 min | 跑第 7 节清单，未勾选项写 `limitations`；`finalize` 收尾 |

增量原则：每条证据卡**立即追加**到对应 JSONL；`assemble` 可反复幂等调用，图内容确定、仅时间戳变化。

## 5. 抽取 / 关系 / 对齐 / 查询口径（详见 references/schema.md）

硬规则：

1. 实体只取原文真实出现对象，不凭常识补概念；`name` 用原文表述，`surface` 保留别名/缩写/大小写变体。
2. 关系只建原文有证据的边：`uses/compares/outperforms/supports/contradicts`（+`other` 须写 note），方向 `source->target`；共现、综述转述、推测不当直接证据；他人工作标 `speaker=cited_other`、`evidence_strength=cited`。
3. 每个实质 node/edge 带独立 `source_id + paragraph_id + 逐字 quote（≤400 字符）`；`paragraph_id` 用 JATS ID，**禁止写 PDF 页码**。
4. 跨篇对齐逐对判定 `merge/keep_separate/unresolved` 并给 `basis`；跨篇 `merge` 必须有同标识或明确等价引文，`generic_term_only` 不得合并。
5. ≥3 条实际执行查询：`question + method + 结果子图 + evidence + unknown`；无结果也是合法结果。

## 6. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py --help
python3 -B scripts/main.py init       # 骨架落盘
python3 -B scripts/main.py check      # 只校验草稿，不写盘
python3 -B scripts/main.py assemble   # 校验 + 导出全部产物
python3 -B scripts/main.py finalize   # 同上 + 打印自检结论
python3 -B scripts/selftest.py        # 好 case / 空输入 / 坏 JSON / 缺 paper 四场景自检
```

## 7. 自检清单（逐条勾选，对应评分维度）

- [ ] 两篇来源的节点同图，各带独立 `source_id`
- [ ] 每个实质 node/edge 有 `source_id`+`paragraph_id`+逐字 `quote`
- [ ] 六类实体只取原文对象；关系类型/方向/条件与原文一致，转述未当直接证据
- [ ] ≥3 条实际执行查询，各有结果子图 + 证据 + `unknown`
- [ ] 跨篇对齐逐对判定，`generic_term_only` 未 merge；未合成不同论文的条件/样本/数值
- [ ] `assemble` 后 `errors=0`、无页样式段落 ID、quote 回溯全部可验证
- [ ] `graph.json`/`graph.csv`/`graph.graphml` 可打开；重复运行结果一致
- [ ] 空输入/坏 JSON/缺 paper 各跑一次退出码 0 且产出合法 `result.json`（`selftest.py` 验证）

## 8. 降级策略（缺数据/缺软件如实标注，不编造）

缺材料 → `status=insufficient_evidence`、`graph=[]`、`limitations` 写缺口；坏 JSON → 坏行记 `validation.bad_jsonl_lines`，其余继续，status 降 `partial`；段落 ID 缺失或引文回溯失败 → 回原文重取，仍无法确认标 `unknown` 或降 `evidence_strength`；跨篇同名无合并依据 → `keep_separate` 并写 note；无可视化软件 → 不影响（GraphML/CSV 为纯文本），limitations 标未可视化；写盘失败 → 至少保留 `init` 骨架（合法 partial），异常写 `change_log`，不崩溃。**严禁编造评测分数、运行结果或科学数据。**
