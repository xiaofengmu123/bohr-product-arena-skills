# 自检与确定性清单（对应评分维度）

本清单是 `scripts/main.py selfcheck` 的人工可读版本。每一条都可由脚本自动复核；
交付前逐条勾选，全部通过后 `selfcheck` 输出 `结论: PASS`。

## A. 六类研究要点（对应“实际效果”40 分）

- [ ] **问题拆解**：`decomposition.md` 含 ≥2 个可独立检索子问题（SQ1..SQn），并标注依赖边与可并行关系。
- [ ] **检索覆盖**：`search_plan.md` 写清检索顺序、来源范围、停止条件；没有多个子问题重复查同一批文献。
- [ ] **证据回链**：每条结论的 `evidence_ids` 命中 `evidence_matrix`；每行证据带 `locator`（`unit_type`+`unit_id`）与逐字 `quote`。
- [ ] **冲突证据**：`uncertainty.conflicts` 逐条并列 `source_a`/`source_b`/`issue`/`resolution`，不静默择一。
- [ ] **综合结论**：`research_product.conclusions` 非空，且与研究问题、证据范围一致。
- [ ] **研究空白**：`uncertainty.gaps`/`pending_human` 显式写出“缺什么、影响什么判断”，不用套话。

## B. 可核验与复跑（对应“实际效果·可核验性”）

- [ ] 每条 quote 逐字取自材料（`evidence_map.json` 的 `quote_integrity` 全为 `verified`）。
- [ ] `tool_calls.jsonl` 记录每一步工具调用的输入参数、返回摘要、失败重试。
- [ ] 结论强度只用 `established` / `inferred` / `conjectural` 三档，且与证据强度匹配。
- [ ] 拆解树、检索式、工具调用记录、证据表、结论可被他人独立复跑。

## C. 确定性与稳定性（对应“可靠体验·运行稳定性”）

- [ ] 同一输入运行两次，`run_manifest.content_sha256` 一致（时间戳不参与哈希）。
- [ ] 证据/结论 id 由 sha256 稳定生成，与添加顺序无关。
- [ ] `result.json` 使用 `sort_keys` 序列化，键序确定。
- [ ] `finalize` 可重复执行而不改变内容哈希（幂等）。

## D. 异常处理（对应“可靠体验·异常处理”）

- [ ] 空输入目录：退出码 0，`status=insufficient_evidence`，不抛异常。
- [ ] 坏 JSON / 坏编码：记入 `errors`/`degradations`，继续处理其余材料。
- [ ] PDF 无文本层：`judgment=extraction_failed` 或记入 `quote_integrity.unverifiable`，不硬读像素。
- [ ] 缺软件 / 缺权限：记入 `limitations`/`errors`，降级为最小合法产物。

## E. 输出契约（对应“可靠体验·调用与易用性” + “生态贡献·文档完整性”）

- [ ] `result.json` 含 `case_id`、题目 `output_contract` 全部字段、`status`/`sources`/`uncertainty`/`change_log`。
- [ ] 配套产物齐备：`report.md`、`evidence_map.json`、`selfcheck.md`、`decomposition.md`、`search_plan.md`。
- [ ] `scripts/selftest.py` 四类烟雾测试全部 PASS。

## 运行方式

```bash
python3 -B scripts/main.py selfcheck --input /input --output /app/output --work /app/work
python3 -B scripts/selftest.py
```
