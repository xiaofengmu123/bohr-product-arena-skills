# 自检清单、降级策略与最小调用示例

## 1. 交付前自检清单（逐条勾选；未勾选项写入 `result.json` 的 `limitations`）

**实际效果（40 分）**
- [ ] primary / secondary 两个来源的节点都在同一张图中，各带独立 `source_id`
- [ ] 每个实质 node/edge 都有 `source_id` + `paragraph_id` + 逐字 `quote`
- [ ] 六类实体（researcher/material/method/task/metric/conclusion）均只取
      原文真实出现对象，无凭常识补概念
- [ ] 关系类型/方向/适用条件与原文一致；共现、转述、推测未写成直接关系
- [ ] ≥3 条实际执行的查询，各有结果子图 + 证据 + `unknown`
- [ ] `graph.json` / `graph.csv` / `graph.graphml` 均可打开、可复核

**对得齐 / 可核验**
- [ ] 跨篇对齐逐对判定 merge/keep_separate/unresolved，`basis` 有引文
- [ ] `merge` 均有同标识或明确等价证据；`generic_term_only` 未判 merge
- [ ] `evidence_map` 每个结论都有 locator + 逐字 quote；`char_offset` 已由
      `assemble` 自动解析；`mismatch` 条目已修或降级
- [ ] 未把两篇的条件/样本/数值合成一个结论；未报告项写入 `unknown` 或
      `limitations`；源内/跨源冲突已记录不静默择一

**可靠体验（10 分）**
- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] `python3 -B scripts/selftest.py` 四个场景全 PASS
- [ ] 空输入 / 缺 paper / 坏 JSON 三种情况各跑一次，均退出码 0 且产出合法
      `result.json`
- [ ] 重复运行 `assemble` 结果一致（图内容确定，仅时间戳变化）
- [ ] 异常写入 `validation.errors` / `limitations`，无崩溃、无编造

## 2. 降级策略

- **缺材料/材料为空**：`status="insufficient_evidence"`，`graph` 为空数组，
  `limitations` 写明缺哪个文件；不编造节点与数值。
- **坏 JSON / 坏编码**：坏行记入 `validation.bad_jsonl_lines`，其余继续处理，
  `status="partial"`。
- **段落 ID 缺失或形似页码**：脚本报 error；退回原文用 JATS 段落 ID 重写；
  找不到标 `unknown`，不自造 `page 1`。
- **引文回溯失败（mismatch）**：把 `quote` 改成原文精确片段或修正
  `paragraph_id`；确属线性化差异在 `note` 说明；仍无法确认则降
  `evidence_strength`。
- **跨篇同名无合并依据**：判 `keep_separate`，`note` 写“同名术语，无同标识/
  等价证据，不得合并”。
- **无 NetworkX/yEd/Gephi**：不影响交付——GraphML/CSV 是纯文本，脚本只用
  标准库；`limitations` 标注“未做图形可视化”。
- **写盘失败**：至少保留 `init` 骨架（合法 partial），异常写 `change_log`，
  进程不崩溃。
- **无底层临床/实验数据、无图像像素、无补充附件**：不得推断其中数值，写
  `unknown` 或 `limitations`。

## 3. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 运行后 3 分钟内先落盘合法骨架
python3 -B scripts/main.py init

# 2) Agent 读 /input 材料后逐行追加草稿（示意一行）
# echo '{"id":"n1","type":"method","name":"sol-gel","source_id":"10.x/y",\
#   "paragraph_id":"p1","quote":"sol-gel","speaker":"author_self",\
#   "evidence_strength":"direct"}' >> /app/work/nodes.jsonl

# 3) 写完 meta.json（summary/sources/uncertainty/limitations/output_contract）
python3 -B scripts/main.py check      # 只校验，不写盘
python3 -B scripts/main.py assemble   # 校验 + 导出全部产物
python3 -B scripts/main.py finalize   # 校验 + 导出 + 打印自检结论
python3 -B scripts/selftest.py        # 交付前自检
```

示意输出（`assemble` 打印，数值仅为示意）：

```text
assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3 ERRORS=0 WARNINGS=0 bad_jsonl=0
```

以上数值仅为示意，不冒充任何正式案例结果。
