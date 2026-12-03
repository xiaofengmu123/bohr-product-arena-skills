# 评分维度 → 产物映射与检查清单

本题为人工评审（满分 100），三个维度。以下把每项评委依据映射到必须写清、可核对的产物位置。

## 1. 科研问题与插件价值（30 分）

| 评委依据 | 分值 | 产物位置 | 通过标准 |
| --- | --- | --- | --- |
| 真实困难 | 15 | `result.json → problem_analysis.roles / handoff_pain / research_impact` + `evidence` | 逐字 `quote` 能说明“共同研究什么、哪一步卡住、影响是什么” |
| 开发理由 | 15 | `result.json → problem_analysis.development_rationale` | 说明结合了原有共享工具/脚本/Skill，哪项操作值得接入 DSH |

检查项：

- [ ] 每个关键结论都有 `locator + quote`，指回材料原文，无虚构引用
- [ ] 未把“可选做法”写成“已发生事实”；材料没说就写 `not_reported`

## 2. 插件解决问题的能力（30 分）

| 评委依据 | 分值 | 产物位置 | 通过标准 |
| --- | --- | --- | --- |
| 新增能力 | 15 | `plugin/SKILL.md` + `plugin/scripts/*.py` + `result.json → plugin.added_capability` | 一位成员留下的材料/证据/方法，另一位能接着使用、核对或补充 |
| 结果可靠 | 15 | `plugin/scripts/*.py` 可执行 + `result.json → plugin.reliability` + `sample/` | 共同产物及贡献可核对；换一份适用材料或修订一次仍能走通 |

检查项：

- [ ] `scripts/main.py`、`scripts/check.py` 仅用标准库，`python3 -B` 可运行
- [ ] 插件脚本有明确输入→输出，产出可复现（确定性）
- [ ] 至少一条“走通”说明：样例输入 → 产物 → 复核点

## 3. 真实使用与科研收益（40 分）

| 评委依据 | 分值 | 产物位置 | 通过标准 |
| --- | --- | --- | --- |
| 实际使用 | 20 | `result.json → real_use.collaborator_evidence` | 至少一位真实合作者用插件完成自己那一步（脱敏批注/修订记录/共同产物佐证） |
| 实际改善 | 20 | `result.json → real_use.measured_improvement / cost_accounting` | 对照原流程，能核实减少追问/返工/错用，且计入成本后收益成立 |

检查项：

- [ ] 有真实材料 → 材料作为 `sources` 逐字引用；无 → `not_reported` + `pending_human`
- [ ] 禁止由作者模拟后填写“已使用”；禁止编造批注、修订记录、改善数据
- [ ] 未获得真实合作者材料时，明确把这三项列为待办，而不是留空或编造

## 通用降级清单

- [ ] 空输入目录 → 退出码 0，`result.json` 状态 `insufficient_evidence`，列出缺口
- [ ] 坏 JSON/坏编码 → 记录 `errors`/`degradations`，其余材料继续处理
- [ ] 缺参数 → `--input/--output/--work` 缺省 `/input`、`/app/output`、`/app/work`
- [ ] 写盘失败 → 最小合法产物，进程不崩溃
- [ ] 重复运行 → 同一输入结果一致（固定随机种子、确定性布局）
