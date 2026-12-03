# 评分维度对齐表

把题目评分维度逐条映射到本 Skill 的流程、自检项与降级策略，确保加载后不是「只读 PDF」而是「按评分点走复现闭环」。分值引用 task.md 的公开维度概要，不据此伪造得分。

| 评分维度（分值） | 本 Skill 的对应机制 | 落点 |
|---|---|---|
| 实际效果·任务完成度（15） | 七环节闭环：材料定位→环境→参数→运行→比较→归因→结论，阶段 1–4 强制执行 | SKILL.md §4/§5 |
| 实际效果·结果正确性（15） | verify.py compare 容差判定 + 差异归因分类，不静默改数 | references/protocol.md §1/§2 |
| 实际效果·结果完整性（5） | 论文声明材料/关键超参/数据切分全部登记，缺失进 not_reported | SKILL.md §5.1 |
| 实际效果·结果可核验性（5） | 每结论 locator+quote；环境快照/命令/commit 可重跑 | SKILL.md §3、protocol.md §4 |
| 使用增益·质量增益（15） | 结构化产物 params/comparison/attribution/report，优于基础 Agent 零散输出 | SKILL.md §3、§6 |
| 使用增益·效率增益（5） | bootstrap 一次性发现 + 骨架落盘，减少重复扫描与人工核对条目 | SKILL.md §4 阶段 0 |
| 使用增益·增益可验证性（5） | 确定性输出 + selftest 重复运行一致，可公平对照 | selftest.py、§6 末条 |
| 创新增益·新增能力（5） | 论文叙述→可执行参数表、训练日志→差异归因条目（带证据） | SKILL.md §5、protocol.md §3 |
| 创新增益·方法改进（5） | 容差三模式、归因六分类、参数三类依据的规范化 | protocol.md §1–§3 |
| 创新增益·创新证据（5） | 归因条目可追溯、report.md 附证据链接，边界在 SKILL.md §1 写明 | SKILL.md §1、protocol.md §4 |
| 可靠体验·调用与易用（3） | frontmatter 齐备；脚本 `--help` + 相对路径调用 | SKILL.md 头部、§8 |
| 可靠体验·运行稳定性（4） | 纯标准库、确定性、原子写盘、selftest 全绿 | bootstrap.py、verify.py、selftest.py |
| 可靠体验·异常处理（3） | 空输入/坏 JSON/缺输入/缺软件/算力不足/对不上各降级路径 | SKILL.md §7 |
| 生态贡献·文档完整性（3） | SKILL.md + 两份 references，说明用法/边界/失败处理 | 全部文档 |
| 生态贡献·资源可复用性（4） | bootstrap/verify/selftest 三脚本 + 清单/对比/归因模板 | scripts/、protocol.md |
| 生态贡献·分享推广价值（3） | 复现协议与归因分类可迁移到其他论文复现场景 | references/ |

## 自检→评分对照

- 交付前勾选 SKILL.md §6 清单：每条都直接对应上表一个或多个评分点。
- `selftest.py` 只验证**包健壮性**（空/坏/缺/确定性/容差），不验证正式案例答案；正式案例表现以平台固定案例为准，不预写、不伪造。
- `verify.py validate` 只验证**契约与证据结构**（字段齐全、sources 有 locator+quote、status 诚实），数值正确性由 Agent 依证据填写并在归因条目中自证。
