# 自检清单、降级策略与最小调用示例

## 1. 提交/交付前自检清单（逐条勾选，对应评分维度）

**实际效果（40 分）**
- [ ] 两个来源（primary / secondary）的节点都出现在同一张图中，且各带独立 `source_id`
- [ ] 每个实质 node/edge 都有 `source_id` + `paragraph_id` + 逐字 `quote`
- [ ] 实体类型覆盖 researcher/material/method/task/metric/conclusion，且只取原文真实对象
- [ ] 关系类型、方向与适用条件与原文一致；共现/转述/推测未写成直接关系
- [ ] 至少 3 条实际执行的查询，各有结果子图 + 证据 + `unknown`
- [ ] `graph.json` / `graph.csv` / `graph.graphml` 均可打开、可复核

**对得齐 / 可核验（含在实际效果）**
- [ ] 跨篇对齐逐对判定 merge/keep_separate/unresolved，且 `basis` 有引文
- [ ] 跨篇 `merge` 均有同标识或明确等价证据；`generic_term_only` 未判 merge
- [ ] 引文通过 `assemble` 的逐字回溯校验（无 `quote does not occur verbatim` 错误）
- [ ] 未把两篇的条件/样本/数值合成一个结论；未报告项写入 `unknown` 或 `limitations`

**可靠体验（10 分）**
- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] `python3 -B scripts/selftest.py` 全部 PASS（help / 空输入 / 缺 paper / 坏 JSON / 二次一致性）
- [ ] 重复运行 `assemble` 结果字节级一致（无墙钟时间、固定排序、内容哈希）
- [ ] 异常被记录到 `validation.errors` / `limitations`，没有崩溃或编造

## 2. 降级策略（缺数据 / 缺软件 / 解析失败）

- **缺材料或材料为空**：`status="insufficient_evidence"`，`graph` 为空结构，`limitations`
  写明缺哪个文件；不编造节点与数值。
- **文本解析失败或坏 JSON**：坏行记入 `validation.bad_jsonl_lines`，其余材料继续处理；
  `status="partial"` 并说明原因。
- **paragraph_id 缺失或形似页码**：脚本报 error；退回原文重读对应段落，用 JATS 段落 ID
  重写；找不到就标 `unknown`，不得自造 `page 1`。
- **引文逐字校验失败**：把 `quote` 改回原文精确片段或修正 `paragraph_id`；确属线性化差异
  时在 `note` 说明，仍无法确认则降级 `evidence_strength`。
- **跨篇术语同名但无合并依据**：判 `keep_separate`，在 `note` 写明"同名术语，无同标识/
  等价证据，不得合并"。
- **无额外软件（无 NetworkX / yEd / Gephi）**：不影响交付——GraphML/CSV 是纯文本，脚本
  只用标准库即可生成；`limitations` 标注"未做图形可视化"。
- **任何写盘/权限失败**：至少保留 `init` 已写出的骨架 `result.json`（合法 partial），把
  异常写入 `change_log`，不让进程崩溃。

## 3. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 立刻落盘骨架（运行后 3 分钟内必须完成）
python3 -B scripts/main.py init

# 2) Agent 读 /input/case.json + task.md + corpus-manifest.json + material.json，
#    再按需读 primary-material.json / secondary-material.json 段落，
#    增量追加草稿（示意一行）：
#   printf '%s\n' '{"id":"n1","type":"method","name":"X-ray diffraction","surface":["XRD"],"source_id":"10.xxxx/yyy","paragraph_id":"p2","quote":"...","evidence_strength":"direct","speaker":"author_self"}' >> /app/work/nodes.jsonl

# 3) 写完 meta.json（含 output_contract 各字段）后校验并导出
python3 -B scripts/main.py check      # 只校验，不写盘
python3 -B scripts/main.py assemble   # 校验 + 确定性导出全部产物
python3 -B scripts/main.py finalize   # 同上并打印自检结论
python3 -B scripts/selftest.py        # 自检：五类场景全部通过
```

示意输出（`assemble` 打印）：

```text
assemble ok: case_id='...' status='ok' nodes=18 edges=24 alignments=6 queries=3 ERRORS=0 WARNINGS=0 bad_jsonl=0 build_hash=sha256:...
```

以上数值仅为示意，不冒充任何正式案例结果。`selftest.py` 只使用本地构造的固定夹具，
不读写 `/input` 或 `/app/output`，不产生正式测试产物。
