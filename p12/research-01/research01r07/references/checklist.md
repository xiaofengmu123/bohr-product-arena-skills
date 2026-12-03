# 运行自检清单（评分维度对应版）

提交/交付前逐条勾选；`scripts/selftest.py` 覆盖第 8–12 条的机器可测部分，`scripts/main.py selfcheck` 覆盖证据回链与逐字回源。

## A. 实际效果（40 分）

- [ ] 问题拆解：`decomposition.md` 含 ≥2 个可独立检索子问题，标注研究对象/机制/方法/时间范围/比较关系与证据要求。
- [ ] 依赖关系：子问题标注前置/可并行；检索计划先查前置、再查依赖项。
- [ ] 检索覆盖：每个子问题至少一条证据；无"只查一个关键词"的伪拆解。
- [ ] 证据回链：每条结论 `evidence_ids` 命中 `evidence_matrix`；每行证据有 `locator + 逐字 quote`。
- [ ] 冲突证据：`uncertainty.conflicts` 逐条并列 `source_a/source_b/issue/resolution`，未静默择一。
- [ ] 综合结论：`research_product.conclusions` 非空、与研究问题及证据范围一致。
- [ ] 研究空白：`uncertainty.gaps`/`pending_human` 显式写"缺什么"（缺某时间段、某人群、某指标），不用套话。

## B. 使用增益（25 分）

- [ ] 质量增益：`evidence_map.json` 提供结论→证据、子问题→证据、来源→证据三层索引，减少人工补证据。
- [ ] 效率增益：`search_plan.md` 写明停止条件，避免无边际追加检索；重复查询同一批文献前先查已有证据卡。
- [ ] 增益可验证：`run_trace.jsonl` 逐条记录 kind/step/action/input/result/status，可复跑每一步。

## C. 创新增益（15 分）

- [ ] 新增能力：结论句逐字回源校验（V14）读真实源文件，而非仅格式检查。
- [ ] 方法改进：原子写 + 幂等 skeleton + 自愈 merge/finalize，中断后可续跑。
- [ ] 创新证据：`selftest.py` 覆盖空输入/坏 JSON/坏编码/超大文件场景并输出 PASS/FAIL。

## D. 可靠体验（10 分）

- [ ] 调用易用：`--help` 退出码 0；相对路径 `scripts/xxx.py` 可直接执行。
- [ ] 运行稳定：`skeleton` 幂等不覆盖已有合法结果；重复运行确定性一致。
- [ ] 异常处理：以下场景全部退出码 0 且留下合法产物：
  - [ ] 空输入目录 → `insufficient_evidence`
  - [ ] 坏 JSON case.json → `input_error`，`errors` 记录
  - [ ] 坏编码材料 → 降级编码读取，`degradations` 记录
  - [ ] 超大文件（>2MB）→ 截断读取，`degradations` 记录
  - [ ] 缺参数 → 缺省 `/input` `/app/output` `/app/work`
  - [ ] 写盘失败 → `errors` 记录，降级最小合法产物

## E. 生态贡献（10 分）

- [ ] 文档完整：SKILL.md 写清用途/适用条件/调用方式/输入输出/异常处理。
- [ ] 资源可复用：`decomposition.md`、`search_plan.md`、证据矩阵模板可被他人复用。
- [ ] 分享价值：运行方法说明与提交版本一致，其他人可按 SKILL.md 独立复跑。

## 提交前命令

```bash
python3 -B scripts/main.py --help            # 退出码 0
python3 -B scripts/selftest.py               # 全 PASS
python3 -B scripts/main.py discover          # 输入清单可读
python3 -B scripts/main.py selfcheck         # 结论: PASS（对真实案例）
```

任一勾选失败都先修再交；正式测试案例、白板与测评结果由平台提供或生成，不提交预写答案。
