# 自检清单、降级矩阵与最小调用示例

## 1. 交付前自检清单（逐条勾选，对应评分维度）

未勾选项必须写入 `result.json` 的 `limitations`，不得口头带过。

**实际效果（40 分）**
- [ ] 两个来源（primary / secondary）的节点都出现在同一张图中，且各带独立 `source_id`
- [ ] 每个实质 node/edge 都有 `source_id` + `paragraph_id` + 逐字 `quote`
- [ ] 实体类型覆盖 researcher/material/method/task/metric/conclusion，且只取原文真实出现对象
- [ ] 关系类型、方向与适用条件与原文一致；共现/转述/推测未写成直接关系
- [ ] 至少 3 条实际执行的查询，各有结果子图 + 证据 + `unknown`
- [ ] `graph.json` / `graph.csv` / `graph.graphml` / `evidence_cards.jsonl` / `report.md` 均可打开、可复核

**对得齐 / 可核验（含在实际效果）**
- [ ] 跨篇对齐逐对判定 merge/keep_separate/unresolved，且 `basis` 有引文
- [ ] 跨篇 `merge` 均有同标识或明确等价证据；`generic_term_only` 未判 merge
- [ ] 引文通过 `assemble` 的逐字回溯校验（无 `quote does not occur in the located source paragraph` 错误）
- [ ] 未把两篇的条件/样本/数值合成一个结论；未报告项写入 `unknown` 或 `limitations`

**降级与不确定性（本版侧重点）**
- [ ] `uncertainty` 用受控类型显式化：未报告、源内冲突、无合并依据、公式线性化、无页码、无底层数据
- [ ] `limitations` 与 `status` 一致：缺数据/缺软件如实标注，不编造
- [ ] `pending_human` 列出需要人工接管的点（若有）
- [ ] 跨篇数值对照若属合成，已标注为 `cross_paper_numeric_synthesis` 而非事实断言

**可靠体验（10 分）**
- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] 空输入 / 缺 paper / 坏 JSON 三种情况各跑一次，均退出码 0 且产出合法 `result.json`
- [ ] 重复运行 `assemble` 结果一致（图内容确定，只有时间戳变化）
- [ ] 异常被记录到 `validation.errors` / `limitations`，没有崩溃或编造
- [ ] `python3 -B scripts/selftest.py` 本地通过（5 场景）

## 2. 降级矩阵

| 场景 | 识别 | status | 动作 |
|-|-|-|-|
| 输入目录为空（无 case.json） | 扫描无文件 | `input_error` | 写合法骨架，`limitations` 写明缺 case.json |
| case.json 坏 JSON | 解析失败 | `input_error` | 同上，`validation` 记录 |
| 有 case.json 但无论文材料 | 无 manifest/material/primary/secondary | `insufficient_evidence` | `graph=[]`，`limitations` 写缺口，不编造 |
| 有材料但未抽到任何 node | nodes.jsonl 空 | `partial` | 继续增量，`summary` 说明覆盖不足 |
| 引文回溯失败 / 页码式段落 ID / 坏 JSONL | `check` 报 ERROR | `partial` | 回原文修正 quote/paragraph_id；坏行记 `bad_jsonl_lines` |
| 跨篇同名无合并依据 | 只有通用术语 | 不降级 | `keep_separate` + note + `generic_term_only` |
| 无可视化软件（无 NetworkX/yEd/Gephi） | 环境缺失 | 不降级 | GraphML/CSV 为纯文本；`limitations` 标注未可视化 |
| 写盘/权限失败 | 异常 | 至少保留骨架 | 异常写 `change_log`，进程不崩溃 |

## 3. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 前 3 分钟内立即落盘骨架
python3 -B scripts/main.py init

# 2) Agent 读 /input/case.json + task.md + corpus-manifest.json + material.json，
#    再按需读 primary-material.json / secondary-material.json，逐条追加草稿（示意一行）：
# echo '{"id":"n1","type":"method","name":"X-ray diffraction","source_id":"10.xxxx/yyy","paragraph_id":"p2","quote":"...","evidence_strength":"direct","speaker":"author_self"}' >> /app/work/nodes.jsonl

# 3) 写对齐/查询/meta 后校验并导出
python3 -B scripts/main.py check      # 只校验，不写盘
python3 -B scripts/main.py assemble   # 校验 + 导出全部产物
python3 -B scripts/main.py finalize   # 同上并打印自检结论
```

示意输出（`assemble` 打印，数值仅为示意，不冒充任何正式案例结果）：

```text
assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3 ERRORS=0 WARNINGS=0 bad_jsonl=0
```

## 4. 预算与复现约束

- 总预算：**900 秒 / 64 次模型请求 / 单次响应 16384 tokens（含 reasoning）**；前 3 分钟必须落盘骨架。
- 每完成一条证据卡立即追加对应 JSONL；`assemble` 幂等可重复调用。
- 固定 id、确定性布局、不引入随机种子以外的排序；图内容与输入一一对应，仅时间戳变化。
- 平台记录模型/案例版本/运行预算/原生轨迹；**参赛者不得编造评测分数、白板或对照结果**。
- 资源约束：≤50 个 UTF-8 文本文件，单文件 ≤500KB，总 ≤2MB，无符号链接。
