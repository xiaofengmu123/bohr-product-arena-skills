# 提交前自检清单与降级策略

## 1. 自检清单（逐条勾选，对应评分维度）

**实际效果 / 结果正确性与完整性**

- [ ] 两篇来源的节点都在同一张图中，各带独立 `source_id`（根 DOI 只属于第一篇）
- [ ] 每个实质 node/edge 都有 `source_id` + `paragraph_id` + 逐字 `quote`（≤400 字符）
- [ ] 实体类型覆盖 researcher/material/method/task/metric/conclusion，且只取原文对象
- [ ] 关系类型、方向与适用条件与原文一致；共现/转述/推测未写成直接关系
- [ ] 至少 3 条实际执行查询，各有 `question` + 结果子图 + `evidence` + `unknown`

**对得齐 / 可核验**

- [ ] 跨篇对齐逐对判定 `merge/keep_separate/unresolved`，`basis` 有依据
- [ ] `merge` 均有同标识或明确等价证据；`generic_term_only` 未判 merge
- [ ] 引文通过 `assemble` 逐字回溯（`validation.quote_mismatches` 为空）
- [ ] 未把两篇的条件/样本/数值合成一个结论；未报告项写入 `unknown` 或 `uncertainty`

**输出契约完整 / 可靠体验**

- [ ] `result.json` 含 `case_id` 与 `output_contract` 全部字段（缺省给 `null`/`[]`，不改名不删键）
- [ ] `status/sources/uncertainty/pending_human/change_log/validation` 齐备且诚实
- [ ] `graph.json / graph.csv / graph.graphml / evidence_cards.jsonl / report.md` 均可打开
- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] 空输入 / 缺 paper / 坏 JSON 三种情况各跑一次，均退出码 0 且产出合法 `result.json`
- [ ] 重复运行 `assemble` 结果一致（图内容确定，仅时间戳变化）

## 2. 自检脚本

```bash
python3 -B scripts/selftest.py
```

脚本在临时目录构建合成输入（空目录、无草稿、有效草稿、坏 JSONL、重复组装），
全部通过退出码 0，否则 1 并列出失败项。合成数据仅供自检，不冒充正式案例答案。

## 3. 降级策略

- **缺材料/材料为空**：`status="insufficient_evidence"`，图为空，`limitations`
  写明缺哪个文件，不编造节点与数值。
- **坏 JSON / 坏编码 / 坏 JSONL**：坏行记入 `validation.bad_jsonl_lines`，
  其余材料继续，`status` 降为 `partial`。
- **`paragraph_id` 缺失或形似页码**：脚本报 error；回原文用 JATS 段落 ID 重写；
  仍无法确认则标 `unknown`，不得自造 `page 1`。
- **引文逐字回溯失败**：把 `quote` 改回原文精确片段或修正 `paragraph_id`；
  属线性化差异时在 `note` 说明，仍无法确认则降 `evidence_strength`。
- **跨篇同名无合并依据**：判 `keep_separate`，`note` 写明原因。
- **无可视化软件**：不影响交付，GraphML/CSV 为纯文本；`limitations` 标注未可视化。
- **写盘失败**：`write_json` 用临时文件 + 原子替换，至少保留 `init` 骨架；
  异常写入 `change_log`，进程不崩溃。
- **严禁编造**：不伪造评测分数、运行结果、DOI、引文或科学数据。

## 4. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 运行后 3 分钟内先落盘合法骨架
python3 -B scripts/main.py init

# 2) 读 /input/case.json + task.md + corpus-manifest.json + material.json，
#    再按需读两篇正文，逐条追加草稿（示意一行）：
#   echo '{"id":"n1","type":"method","name":"X-ray diffraction",...}' >> /app/work/nodes.jsonl

# 3) 校验与导出（可反复、幂等）
python3 -B scripts/main.py check
python3 -B scripts/main.py assemble
python3 -B scripts/main.py finalize
```

示意输出：

```text
assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3 ERRORS=0 WARNINGS=0 bad_jsonl=0
```

以上数值仅为示意，不冒充任何正式案例结果。
