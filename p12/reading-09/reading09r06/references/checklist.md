# 自检清单、降级策略与最小调用示例

## 1. 提交/交付前自检清单（对应评分维度，逐条勾选）

未勾选项写入 `result.json` 的 `limitations`，不得静默通过。

**实际效果（40 分）**

- [ ] 两个来源（primary / secondary）的节点都在同一张图中，各带独立 `source_id`
- [ ] 每个实质 node/edge 都有 `source_id` + `paragraph_id` + 逐字 `quote`
- [ ] 六类实体均只取原文真实出现对象，无常识补全；`surface` 只存别名变体
- [ ] 关系类型、方向、条件与原文一致；共现/转述/推测未写成直接关系
- [ ] ≥3 条实际执行的查询，各有结果子图 + 证据 + `unknown`
- [ ] `graph.json`/`graph.csv`/`graph.graphml` 均可打开、可复核

**对得齐 / 可核验（含在实际效果）**

- [ ] 跨篇对齐逐对判定 `merge/keep_separate/unresolved`，`basis` 与 `evidence` 齐全
- [ ] 跨篇 `merge` 均有同标识或明确等价证据；`generic_term_only` 未判 merge
- [ ] `evidence_records.jsonl` 每条引文通过逐字回溯（`check` 无 mismatch error）
- [ ] `kg_model.json` 的 evidence_ids 引用可解析；段落 ID 是 JATS ID，无页码式写法
- [ ] 未把两篇的条件/样本/数值合成一个结论；未报告项写入 `unknown`/`unresolved`/`limitations`

**可靠体验（10 分）**

- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] 空输入 / 缺 paper / 坏 JSON 三种情况各跑一次，均退出码 0 且产出合法 `result.json`
- [ ] 重复运行 `assemble` 结果一致（图内容确定，只有时间戳变化）
- [ ] 异常被记录到 `validation.errors`/`limitations`，没有崩溃或编造

**创新与增益（结构分）**

- [ ] `plan.json` 反映抽取计划与预算分配，不是事后补写
- [ ] `evidence_records.jsonl` 是唯一事实来源，node/edge/alignment 均可回指
- [ ] `kg_model.json` 在组装前完整记录归一化与对齐决策
- [ ] 增量更新保留既有编号与证据行，新增/合并/冲突有明确记录

## 2. 降级策略（缺数据 / 缺软件 / 解析失败）

- **缺材料或材料为空**：`status="insufficient_evidence"`，`graph` 为空，`limitations` 写明缺
  哪个文件；不编造节点与数值。
- **坏 JSON/坏编码/坏 JSONL 行**：坏行记入 `validation.bad_jsonl_lines`，其余继续处理；
  `status="partial"` 并说明原因。
- **paragraph_id 缺失或形似页码**：脚本报 error；退回原文重读，用 JATS 段落 ID 重写；找不到就
  标 `unknown`，不得自造 `page 1`。
- **引文逐字校验失败（mismatch）**：把 `quote` 改回原文精确片段或修正 `paragraph_id`；属线性化
  差异在 `note` 说明，仍无法确认则降 `evidence_strength`。
- **段落文本无法自动索引（missing）**：脚本只给 warning，不硬判错；Agent 应确认 quote 来自
  原文并在 `note` 说明索引缺口。
- **跨篇术语同名但无合并依据**：判 `keep_separate`，`note` 写明“同名术语，无同标识/等价证据，
  不得合并”。
- **查询无结果**：保留查询，`unknown` 写清“无该类关系/无匹配节点”，不删除查询、不伪造子图。
- **无可视化软件（NetworkX/yEd/Gephi）**：不影响交付——GraphML/CSV 为纯文本，脚本只用标准库
  生成；`limitations` 标注“未做图形可视化”。
- **写盘/权限失败**：至少保留 `init` 已写出的骨架 `result.json`（合法 partial），异常写入
  `change_log`，不让进程崩溃。
- **总预算不足**：先保证 3 分钟内落盘骨架，再按 证据→建模→查询→导出 的顺序增量推进，任何时点
  中断都保留可复核的 partial。

## 3. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 立刻落盘骨架（运行后 3 分钟内必须完成）
python3 -B scripts/main.py init

# 2) Agent 读 /input/case.json + task.md + corpus-manifest.json + material.json，
#    再按需读 primary-material.json / secondary-material.json 段落，
#    增量追加证据台账（示意一行）：
#   echo '{"id":"ev01","kind":"entity","source_id":"10.1000/paper-a","paragraph_id":"p3","quote":"X-ray diffraction","speaker":"author_self","strength":"direct"}' >> /app/work/evidence_records.jsonl

# 3) 写 kg_model.json（canonical entities + validated relations + alignment_decisions）
#    与 queries.jsonl（question + method + params），然后校验并导出
python3 -B scripts/main.py check      # 只校验，不写盘
python3 -B scripts/main.py assemble   # 校验 + 组装 + 执行查询 + 导出全部产物
python3 -B scripts/main.py finalize   # 同上并打印自检结论
python3 -B scripts/selftest.py        # 四项回归自检
```

示意输出（`assemble` 打印）：

```text
assemble ok: case_id='case-x' status='ok' nodes=18 edges=24 alignments=6 queries=3 ERRORS=0 WARNINGS=0 bad_jsonl=0
```

以上数值仅为示意，不冒充任何正式案例结果。
