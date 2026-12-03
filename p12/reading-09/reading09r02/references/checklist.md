# 自检清单、降级策略与最小调用示例

## 1. 交付前自检清单（对应评分维度，逐条勾选）

未勾选项写入 `result.json` 的 `limitations`，不得静默跳过。

**实际效果（40 分）**
- [ ] primary / secondary 两篇的节点都出现在同一张图中，各带独立 `source_id`
- [ ] 每个实质 node/edge 都有 `source_id` + `paragraph_id` + 逐字 `quote`（≤400 字符）
- [ ] 六类实体只取原文真实出现对象；关系类型、方向、条件与原文一致，转述未写成直接关系
- [ ] ≥3 条实际执行的查询，各有结果子图 + 证据 + `unknown`
- [ ] `graph.json` / `graph.csv` / `nodes.csv` / `graph.graphml` 均可打开、可复核

**对得齐 / 可核验**
- [ ] 跨篇对齐逐对判定 merge/keep_separate/unresolved，`basis` 有引文
- [ ] 跨篇 `merge` 有同标识或明确等价引文；`generic_term_only` 未判 merge
- [ ] `assemble` 后 `ERRORS=0`（无 quote 回溯失败、无页码式段落 ID、无坏 JSONL）
- [ ] 未合成两篇的条件/样本/数值；未报告项写入 `unknown` 或 `limitations`

**可靠体验（10 分）**
- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] `python3 -B scripts/selftest.py` 17/17 通过（空输入/缺 paper/坏 JSON 均退出码 0 且产出合法 result.json）
- [ ] 重复 `assemble` 图内容一致（仅时间戳/change_log 变化）
- [ ] 异常写入 `validation.errors` / `limitations`，无崩溃、无编造

## 2. 降级策略

- **空输入目录**：`status="insufficient_evidence"`，`graph={"nodes":[],"edges":[],"canonical_nodes":[]}`，
  `limitations` 写明缺哪些文件；不编造节点/数值。
- **缺一篇 paper**：只处理现有材料，另一篇相关节点/查询写 `unknown`；不影响退出码。
- **坏 JSON / 坏编码**：坏行记入 `validation.bad_jsonl_lines`，其余继续，`status="partial"`。
- **paragraph_id 缺失或形似页码**：脚本报 error；回原文重读对应段落用 JATS 段落 ID 重写；
  找不到标 `unknown`，不得自造 `page 1`。
- **quote 逐字校验失败**：把 `quote` 改回原文精确片段或修正 `paragraph_id`；线性化差异写
  `note`；仍无法确认则降 `evidence_strength` 并在 `uncertainty` 说明。
- **跨篇同名无合并依据**：`keep_separate` 并写 note，不得合并。
- **无可视化软件**：不影响交付，GraphML/CSV 为纯文本；`limitations` 标注未做图形可视化。
- **写盘/权限失败**：至少保留 `init` 已写出的合法 partial `result.json`，异常写 `change_log`，
  进程不崩溃。
- **严禁编造**评测分数、运行结果、DOI、数值或科学数据；缺就是缺。

## 3. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 运行后 3 分钟内先落盘合法 partial 骨架（不依赖读完论文）
python3 -B scripts/main.py init

# 2) 读 /input/case.json + task.md + corpus-manifest.json + material.json，
#    按需读两篇正文，逐条增量追加草稿（示意一行）：
#   echo '{"id":"n1","type":"method","name":"X-ray diffraction",...}' >> /app/work/nodes.jsonl

# 3) 阶段推进时记录预算（可选，用于自查进度）
python3 -B scripts/main.py checkpoint phase1_build "read both paper bodies"

# 4) 只校验不写盘 -> 修正 -> 导出
python3 -B scripts/main.py check
python3 -B scripts/main.py assemble   # 校验 + 导出全部产物
python3 -B scripts/main.py finalize   # 同上并打印自检结论

# 5) 端到端鲁棒性自检（合成数据，非正式案例）
python3 -B scripts/selftest.py
```

示意输出（`assemble`，数值仅为示意）：

```text
assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3
ERRORS=0 WARNINGS=0 bad_jsonl=0
```

以上数值仅为示意，不冒充任何正式案例结果。
