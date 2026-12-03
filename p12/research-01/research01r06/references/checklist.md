# 自检清单（提交/交付前逐条勾选）

对应题目评分维度。`python3 -B scripts/selftest.py` 覆盖空输入/坏 JSON/正常路径；`python3 -B scripts/main.py selfcheck` 校验最终产物。两条都必须退出码 0。

## 实际效果（40 分）

- [ ] 问题拆解：`plan.json` 含 ≥2 个可独立检索子问题，每个带 `facet`，`dependencies` 标注了前置关系。
- [ ] 检索覆盖：每个子问题的 `search_actions` 写清 `source_scope` 与 `stop_conditions`，无重复查同一批文献。
- [ ] 证据回链：`evidence_matrix` 每行有 `locator + quote`，每条结论的 `evidence_ids` 命中证据矩阵。
- [ ] 冲突证据：`uncertainty.conflicts` 逐条并列 `source_a/source_b/issue/resolution`，未静默择一。
- [ ] 综合结论：`research_product.conclusions` 非空且与研究问题、证据范围一致。
- [ ] 研究空白：`uncertainty.gaps`/`pending_human` 写出“缺什么”，不用套话。

## 使用增益（25 分）

- [ ] 质量：结论逐字回源，`selfcheck` 的 `quote_integrity_verified` 为 PASS（false quote 会被标记失败）。
- [ ] 效率：一次检索对应一个子问题，`trace.jsonl` 记录参数/摘要/重试，无重复轮次。
- [ ] 可验证：同一输入重复运行，`evidence_cards.jsonl` 与 `result.json` 的 id 一致，`matrix_matches_cards` 为 PASS。

## 创新增益（15 分）

- [ ] 中间表示：`plan.json`/`figure_model.json`/`evidence_cards.jsonl`/`trace.jsonl` 由脚本消费并复制到输出。
- [ ] 图/表抽取：`figure_model.json` 的数值均带 `source + locator`，与证据矩阵一致。
- [ ] 方法边界：`references/intermediate-representations.md` 写明 IR 结构，他人可复用。

## 可靠体验（10 分）

- [ ] 触发调用：`python3 -B scripts/main.py --help` 退出码 0。
- [ ] 稳定：`skeleton → plan → merge → finalize → selfcheck` 五步可完整跑通。
- [ ] 异常：空输入/坏 JSON/坏编码/PDF 无文本层均记录到 `errors`/`degradations`/`limitations`，退出码 0。

## 生态贡献（10 分）

- [ ] 文档：SKILL.md 写清用途、适用条件、输入输出、异常处理、预算与降级。
- [ ] 复用：脚本仅标准库；IR 模板可复制到其他深度研究任务。
- [ ] 诚实：不预置案例答案、不伪造分数与运行痕迹。
