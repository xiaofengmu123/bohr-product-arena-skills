# 自检清单、降级策略与最小调用示例

## 1. 提交/交付前自检（逐条勾选，对应评分维度）

**实际效果 / 抽得准 / 连得对（40 分）**
- [ ] primary / secondary 两来源的节点都在同一图中，各带独立 `source_id`
- [ ] 每个实质 node/edge 都有 `source_id` + `paragraph_id` + 逐字 `quote`
- [ ] 六类实体只取原文对象；关系类型/方向/条件与原文一致，转述未当直接证据
- [ ] 跨篇对齐逐对判定 `merge/keep_separate/unresolved`，`basis` 有引文
- [ ] 跨篇 `merge` 有同标识或明确等价引文；`generic_term_only` 未判 merge

**查得到 / 回得去（含在实际效果）**
- [ ] ≥3 条实际执行查询，各有结果子图 + 证据 + `unknown`
- [ ] `assemble` 后 `ERRORS=0`（无引文回溯失败、无页码式段落 ID）
- [ ] `graph.json` / `graph.csv` / `graph.graphml` 均可打开、可复核
- [ ] 未把两篇条件/样本/数值合成一个结论；未报告项写入 `unknown`/`limitations`

**可靠体验 / 鲁棒性（10 分）**
- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] `python3 -B scripts/selftest.py` 全部通过（空输入、缺 paper、坏 JSON、坏 JSONL、超大文件、重复运行）
- [ ] 重复运行 `assemble` 图内容确定（只有时间戳变化）
- [ ] 异常写入 `validation` / `limitations` / `change_log`，无崩溃、无编造

## 2. 降级策略

- **空输入 / 无材料**：`status="insufficient_evidence"`，`graph=[]`，`limitations` 写明缺口，不编造节点/数值。
- **case.json 缺失或坏 JSON**：按默认契约键回填，`status` 降 `input_error`/`partial`，不崩溃。
- **坏 JSONL 行**：记入 `validation.bad_jsonl_lines`，其余行继续，`status` 降 `partial`。
- **超大输入文件（>4 MiB）**：跳过并写入 `limitations`，其余材料继续。
- **paragraph_id 缺失或形似页码**：脚本报 error；回原文重读用 JATS 段落 ID 重写，找不到标 `unknown`。
- **引文逐字校验失败**：把 `quote` 改回原文精确片段或修正 `paragraph_id`；确属线性化差异在 `note` 说明，仍无法确认降 `evidence_strength`。
- **跨篇同名无合并依据**：判 `keep_separate`，`note` 写明“同名术语，无同标识/等价证据，不得合并”。
- **无可视化软件**：不影响交付，GraphML/CSV 为纯文本；`limitations` 标注未做图形可视化。
- **写盘失败**：`write_json`/`write_text` 返回错误并记录，`init` 骨架仍在，进程退出码 0。

## 3. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 运行后 3 分钟内先落盘骨架（不依赖读完论文）
python3 -B scripts/main.py init

# 2) Agent 读 /input/case.json + task.md + corpus-manifest.json + material.json，
#    再按需读 primary/secondary-material.json，增量追加草稿（示意一行）：
#   echo '{"id":"n1","type":"method","name":"X-ray diffraction","source_id":"10.xxxx/yyy","paragraph_id":"p2","quote":"...","evidence_strength":"direct","speaker":"author_self"}' >> /app/work/nodes.jsonl

# 3) 写完 meta.json（含 output_contract 额外字段）后校验并导出
python3 -B scripts/main.py check
python3 -B scripts/main.py assemble
python3 -B scripts/main.py finalize
```

示意输出（`assemble` 打印，数值仅示意，不冒充正式结果）：

```text
assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3 ERRORS=0 WARNINGS=0 bad_jsonl=0
```

## 4. 交付文件说明

| 文件 | 内容 |
|---|---|
| result.json | `case_id` + output_contract 全部字段 + `status`/`sources`/`uncertainty`/`limitations`/`pending_human`/`change_log`/`validation`/`runtime` |
| graph.json | 确定性 nodes+edges 主图 |
| graph.csv / graph_edges.csv | 节点表 / 边表 |
| graph.graphml | 可编辑有向图（纯文本） |
| evidence_cards.jsonl | 每节点/边/对齐一张证据卡 |
| report.md | 人读报告 |
