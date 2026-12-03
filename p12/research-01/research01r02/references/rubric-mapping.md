# 自检项 ↔ 评分维度对照（可复用）

本表把 `SKILL.md` 第 6 节自检清单逐条映射到题面评分维度，供自查"覆盖了哪些考察点、还差哪些"。每项只对应一行，`selfcheck` 输出的勾选项即本表左列。

| 自检项 | 评分维度 | 考察点 | 本包如何证明 |
|-|-|-|-|
| 问题拆解 ≥2 子问题 + 依赖 | 实际效果 / 创新增益 | 拆解、检索覆盖 | `decomposition.md` + `search_plan.md`，阶段 P1 落盘 |
| 检索计划顺序/范围/停止条件 | 使用增益 / 实际效果 | 效率、可复核 | 停止条件写在 `search_plan.md`，避免重复检索 |
| 结论 evidence_ids 命中矩阵 | 实际效果 | 证据回链、结果正确性 | `selfcheck` 的 `conclusion_backrefs` |
| 每行证据 locator + 逐字 quote | 实际效果 / 生态贡献 | 可核验性 | `selfcheck` 的 `evidence_fields` + `quote_integrity` |
| quote 逐字回源全部 verified | 实际效果 / 创新增益 | 结果正确性、方法改进 | `evidence_map.json` 的 `quote_integrity` |
| 冲突证据并列 source_a/b/issue | 实际效果 | 冲突证据 | `uncertainty.conflicts` 结构校验 |
| 综合结论与研究问题一致 | 实际效果 | 任务完成度、综合结论 | `research_product` + `report.md` |
| 研究空白非套话 | 实际效果 | 研究空白 | `gaps` 套话检测 + `pending_human` |
| `selfcheck` PASS + JSON 可解析 | 可靠体验 | 运行稳定性 | `scripts/main.py selfcheck` |
| 异常输入记录且退出码 0 | 可靠体验 | 异常处理 | `scripts/selftest.py` 四个烟雾用例 |
| P0 早落盘 + 进度账本 | 可靠体验 | 调用易用性、失败恢复 | `skeleton`→`phase`→`status`，重跑保留账本 |

## 复用方式

- 换任务类型时，只改 `SKILL.md` 第 1 节"使用/不使用"与第 3 节 `research_product.type` 的枚举，不改脚本。
- 校验逻辑全部集中在 `core_impl.validate_result`，加新自检项时在该函数增加一个 checklist 键，并在 `selfcheck` 的 labels 列表补一行文案。
- 证据卡/冲突/空白三套字段规范在 `references/evidence-rules.md`，可直接复制为子任务模板。
