# 评分维度对齐、自检清单与降级策略

本文件把题目五个评分维度**逐条**映射到执行流程、自检项和可核验产物。提交前
逐条勾选；未勾选项如实写入 `result.json` 的 `limitations`，不得编造。

## 1. 评分维度 → 流程 → 自检项 → 产物（对齐表）

| 评分维度（分值） | 对应流程步骤 | 自检项 | 可核验产物 |
|---|---|---|---|
| 实际效果·任务完成度（15） | 阶段 1 建图 + 阶段 2 查询 | 两来源节点同图、≥3 条实际查询 | `result.json.graph` / `queries` |
| 实际效果·结果正确性（15） | 阶段 1 抽取/连边 | 实体只取原文对象、关系方向与原文一致 | `nodes.jsonl` + `edges.jsonl` + 回溯校验 |
| 实际效果·结果完整性（5） | 阶段 1–2 | 覆盖六类实体、五种关系、证据字段与查询 | `validation.counts` |
| 实际效果·结果可核验性（5） | 阶段 3 校验导出 | 逐字引文可回溯、对齐/冲突有记录 | `evidence_cards.jsonl` / `report.md` |
| 使用增益·质量增益（15） | 全流程 | 相同材料下比裸 Agent 更结构化、更少漏错 | `report.md` 的实体/关系/对齐表 |
| 使用增益·效率增益（5） | 增量 JSONL 草稿 | 一次追加一条，避免逐篇人工摘录返工 | `/app/work/*.jsonl` 追加式 |
| 使用增益·增益可验证性（5） | 阶段 4 自检 | `assemble` 幂等、重复运行图内容一致 | `selftest.py` 确定性用例 |
| 创新增益·新增能力（5） | 阶段 2 对齐 | 跨篇对齐、证据绑定、增量更新 | `alignments.jsonl` |
| 创新增益·方法改进（5） | 全流程 | 实体规范化、关系约束、逐字回溯、冲突处置 | `core.py` 的受控词表与回溯 |
| 创新增益·创新证据（5） | 阶段 4 自检 | 说明相对裸 Agent 的边界与价值 | `SKILL.md` 第 7 节设计取舍 |
| 可靠体验·调用与易用性（3） | 阶段 0 骨架 | `main.py --help` 退出码 0、路径缺省正确 | 命令行 |
| 可靠体验·运行稳定性（4） | 阶段 3–4 | 不同主题/重复运行稳定产出 | `selftest.py` 三场景 |
| 可靠体验·异常处理（3） | 降级策略 | 缺文献/坏 JSON/同名/冲突/无结果均有处置 | `validation.errors` / `limitations` |
| 生态贡献·文档完整性（3） | 本文档 | 实体关系定义、依赖、示例、适用范围齐全 | `references/schema.md` |
| 生态贡献·资源可复用性（4） | 全流程 | Skill+脚本+schema+查询模板可复用 | `scripts/*.py`、`references/*.md` |
| 生态贡献·分享推广价值（3） | 交付 | 沉淀可分享样例与标注经验 | `report.md` 模板 |

## 2. 交付前自检清单

**实际效果（40）**
- [ ] 两来源（primary / secondary）节点在同一 `graph`，各带独立 `source_id`
- [ ] 每个实质 node/edge 有 `source_id` + `paragraph_id` + 逐字 `quote`
- [ ] 实体类型覆盖 researcher/material/method/task/metric/conclusion，且只取原文对象
- [ ] 关系类型/方向/条件与原文一致；共现/转述/推测未写成直接关系
- [ ] ≥3 条实际执行查询，各有结果子图 + 证据 + `unknown`
- [ ] `graph.json` / `graph.csv` / `graph.graphml` 可打开、可复核

**对得齐 / 可核验**
- [ ] 跨篇对齐逐对判定 merge/keep_separate/unresolved，且 `basis` 有引文
- [ ] 跨篇 `merge` 均有同标识或明确等价证据；`generic_term_only` 未判 merge
- [ ] 引文通过 `assemble` 逐字回溯校验（无 `quote does not occur verbatim` 错误）
- [ ] 未把两篇的条件/样本/数值合成一个结论；未报告项写入 `unknown` 或 `limitations`

**可靠体验（10）**
- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] `python3 -B scripts/selftest.py` 全部 PASS（空输入 / 坏 JSON / 缺 paper / happy path）
- [ ] 重复运行 `assemble` 图内容确定，只有时间戳变化
- [ ] 异常记录到 `validation.errors` / `limitations`，没有崩溃或编造

## 3. 降级策略

- **缺材料或材料为空**：`status=insufficient_evidence`，`graph` 空数组，
  `limitations` 写明缺哪个文件；不编造节点与数值。
- **坏 JSON / 坏编码 / 坏 JSONL 行**：坏行记入 `validation.bad_jsonl_lines`，
  其余材料继续处理；`status=partial` 并说明原因。
- **paragraph_id 缺失或形似页码**：脚本报 warning；退回原文重读对应段落，用
  JATS 段落 ID 重写；找不到就标 `unknown`，不得自造 `page 1`。
- **引文逐字校验失败**：把 `quote` 改回原文精确片段或修正 `paragraph_id`；
  确属线性化差异时在 `note` 说明，仍无法确认则降级 `evidence_strength`。
- **跨篇术语同名但无合并依据**：判 `keep_separate`，note 写明“同名术语，无
  同标识/等价证据，不得合并”。
- **无额外软件**：GraphML/CSV 为纯文本，脚本只用标准库即可生成；未做图形
  可视化时在 `limitations` 标注。
- **写盘/权限失败**：至少保留 `init` 已写出的 `result.json` 骨架（合法 partial），
  异常写入 `change_log`，进程不崩溃。
- **禁止编造**：评测分数、运行结果、科学数据一律不得伪造。

## 4. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 运行后 3 分钟内落盘骨架
python3 -B scripts/main.py init

# 2) 增量追加草稿（示意一行，实际由 Agent 按 schema.md 写入）
# echo '{"id":"n1","type":"method","name":"XRD","source_id":"10.x/y","paragraph_id":"p2","quote":"...","evidence_strength":"direct","speaker":"author_self"}' >> /app/work/nodes.jsonl

# 3) 校验并导出
python3 -B scripts/main.py check      # 只校验，不写盘
python3 -B scripts/main.py assemble   # 校验 + 导出全部产物
python3 -B scripts/main.py finalize   # 同上并打印自检结论

# 4) 交付前自检
python3 -B scripts/selftest.py
```

示意输出（`assemble` 打印；数值仅为示意）：

```text
assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3 ERRORS=0 WARNINGS=0 bad_jsonl=0
```

以上数值不冒充任何正式案例结果。
