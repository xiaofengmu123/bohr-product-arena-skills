# 交付自检清单（checklist）

提交/交付前按此顺序自检，逐条对应评分维度。任何 FAIL 都必须修复后再交。

## A. 契约与运行（工具自检）

- [ ] `python3 scripts/main.py init` 退出码 0，产出合法 `/app/output/result.json`。
- [ ] `python3 scripts/main.py finalize` 退出码 0，补齐缺失字段且不改动已填内容。
- [ ] `python3 scripts/check.py` 退出码 0（允许 WARN，不允许 FAIL）。
- [ ] 空目录 / 坏 JSON / 缺输入三种情况各跑一次，均不崩溃且 `status` 如实标注。

## B. 科研问题与插件价值（30 分）

- [ ] 真实困难：能说明原做法卡在哪一步、会漏掉什么证据、对后续研究有何影响。
- [ ] 开发理由：说明"逐条带 quote 的证据表"为什么适合这一步（减少翻原文、避免抄错）。

## C. 解决问题的能力（30 分）

- [ ] 新增能力：`analysis.md` + `evidence_map.json` 是真实处理材料得到的，换一份材料仍能跑通。
- [ ] 结果可靠：每条结论/数值用 `locator` + `quote` 回原文核对；冲突未隐藏、缺口未填充。

## D. 真实使用与收益（40 分）

- [ ] 实际使用：产物标注用在本研究的哪一步（`analysis.md`「使用位置」段）。
- [ ] 实际改善：写明省下多少翻查/核对成本、避免哪些错误，且计入准备成本后收益仍成立。

## E. 诚实性（一票否决项）

- [ ] 未编造数值、引用、DOI、页码。
- [ ] 材料不足时输出 `insufficient_evidence`，而非示例填充。
- [ ] 任何未确认内容都带 `pending_human`/`not_reported`/`uncertainty` 标注。
