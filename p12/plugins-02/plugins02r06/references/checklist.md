# 自检与评分维度对照清单

## 提交前自检

- [ ] `python scripts/main.py --help` 退出码 0
- [ ] 空目录运行：退出码 0，`result.json` 合法，`status=insufficient_evidence`
- [ ] 坏 JSON / 坏编码：不崩溃，错误记入 `errors` / `degradations`
- [ ] `result.json` 含 `case_id` + 全部 output_contract 键 + `status/sources/uncertainty/change_log`
- [ ] 每个关键结论有 locator + 逐字 quote
- [ ] 冲突信息均保留并标 `source_conflict`
- [ ] 主产物可打开、格式合法；两次运行输出一致（确定性）
- [ ] 换一份适用材料或修订一次仍走通

## 评分维度 → 必须满足的产出

| 评分维度 | 分值 | 本 Skill 对应产出 |
| --- | --- | --- |
| 真实困难 | 15 | 题面 + 原始材料被完整列入 `sources`；冲突/缺口不隐藏 |
| 开发理由 | 15 | SKILL.md「角色与何时使用」说明协作操作为何值得接入 |
| 新增能力 | 15 | `merged_*` / `figure_review` / `handoff_summary` 让下一人可接着用 |
| 结果可靠 | 15 | `evidence_map` 溯源 + 确定性运行 + 换料仍走通 |
| 实际使用 | 20 | 成员批注、修订记录、共同产物如实附于材料，脚本不伪造 |
| 实际改善 | 20 | 用 `change_log` / `pending_human` 记录核对与维护成本 |

## 诚实性红线

- 不编造分数、运行结果、DOI、引用或结论。
- 合作者使用情况若为模拟，必须在 `uncertainty` 中如实说明（对应「真实使用与科研收益」）。
- 材料不足时 `status` 只能是 `insufficient_evidence` 或 `partial`。
