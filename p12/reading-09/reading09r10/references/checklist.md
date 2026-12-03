# 自检清单与降级策略

## 1. 提交/交付前自检（逐条勾选，对应评分维度）

**实际效果 / 结果正确性（40 分档）**

- [ ] primary / secondary 两个来源的节点都在同一张图中，各带独立 `source_id`
- [ ] 每个实质 node/edge 都有 `source_id` + `paragraph_id` + 逐字 `quote`
- [ ] 六类实体只取原文真实出现对象；关系类型、方向、条件与原文一致，转述未当直接证据
- [ ] 至少 3 条实际执行查询，各有结果子图 + 证据 + `unknown`
- [ ] `graph.json` / `graph.graphml` / CSV / `evidence_cards.jsonl` / `report.md` 可打开、可复核

**对得齐 / 可核验**

- [ ] 跨篇对齐逐对判定 `merge/keep_separate/unresolved`，`basis` 有引文依据
- [ ] 跨篇 `merge` 均有同标识或明确等价证据；`generic_term_only` 未判 merge
- [ ] `assemble` 后引文逐字回溯无 `quote does not occur verbatim` 错误
- [ ] 未把两篇的条件/样本/数值合成一个结论；未报告项写入 `unknown` 或 `limitations`

**可靠体验（10 分档）**

- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] 空输入 / 坏 JSON / 缺 paper 三种情况各跑一次，退出码 0 且产出合法 `result.json`
- [ ] 重复运行 `assemble` 结果一致（图内容确定，仅时间戳变化）
- [ ] 异常写入 `validation.errors` / `limitations`，无崩溃、无编造

**创新证据**

- [ ] 追加式账本支持增量更新：新论文只追加记录，既有 `id` 不变，合并/冲突用新记录声明
- [ ] 三段校验（语法 → 溯源 → 语义）顺序固定，任一阶段失败不影响其余材料继续处理

## 2. 降级策略（缺数据 / 缺软件 / 解析失败）

- **缺材料或材料为空**：`status="insufficient_evidence"`，`graph` 为空数组，`limitations`
  写明缺哪个文件；不编造节点与数值。
- **坏 JSON / 坏编码 / 坏账本行**：坏行记入 `validation.bad_jsonl_lines`，其余行继续，
  `status="partial"`。
- **`paragraph_id` 缺失或形似页码**：报 error；退回原文重读，用 JATS 段落 ID 重写；
  找不到标 `unknown`，不得自造 `page 1`。
- **引文逐字校验失败**：改回原文精确片段或修正 `paragraph_id`；确属线性化差异时在 `note`
  说明；仍无法确认则降级 `evidence_strength`。
- **跨篇术语同名但无合并依据**：判 `keep_separate`，`note` 写明“同名术语，无同标识/等价
  证据，不得合并”。
- **无额外软件（无 NetworkX / yEd / Gephi）**：不影响交付——GraphML/CSV 为纯文本，标准库
  即可生成；`limitations` 标注未做图形可视化。
- **任何写盘/权限失败**：至少保留 `init` 已写出的 `result.json` 骨架（合法 partial），异常
  写入 `change_log`，进程不崩溃。

## 3. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 3 分钟内先落盘合法骨架（不依赖读完论文）
python3 -B scripts/main.py init

# 2) 读 /input/case.json + task.md + corpus-manifest.json + material.json，
#    按需读两篇正文，逐条追加事实到账本（示意一行）：
#   echo '{"op":"entity","id":"n1","type":"method","name":"X-ray diffraction","source_id":"10.xxxx/yyy","paragraph_id":"p2","quote":"...","evidence_strength":"direct","speaker":"author_self"}' >> /app/work/ledger.jsonl

# 3) 校验 / 导出 / 收尾
python3 -B scripts/main.py check
python3 -B scripts/main.py assemble
python3 -B scripts/main.py finalize
python3 -B scripts/selftest.py     # 提交前自检（退出码 0 为通过）
```

示意输出（`assemble` 打印，数值仅为示意）：

```text
assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3 errors=0 warnings=0 bad_jsonl=0
```
