# 评分维度对应关系与降级检查表

## 1. 评分维度对应

| 评分维度（分值） | 本 Skill 如何体现 | 核对产物 |
| --- | --- | --- |
| 真实困难（15） | 材料清单与证据逐字片段说明成员共同研究内容与配合点 | `result.json.sources` / `evidence` |
| 开发理由（15） | 场景识别切合"筛文献分歧合并"或"配图核对"协作操作 | `result.json.scenario` / 主产物 |
| 新增能力（15） | 上一位成员的结论被合并为下一位可直接使用/核对/补充的产物 | `merged_screening.csv` / `figure_map.json` / `disagreements.md` |
| 结果可靠（15） | 确定性输出、可重复运行、证据可核对、换材料仍走通 | 重复运行 `main.py` |
| 实际使用（20） | 至少一位真实合作者使用产物完成下一步（由提交材料佐证） | 合作者批注/修订记录/共同产物 |
| 实际改善（20） | 减少追问/返工/错用，扣除整理核对成本后收益成立 | 使用说明与对照记录 |

自动化只能覆盖"解决问题能力"与"结果可靠"的技术部分；"真实使用与科研收益"需真实合作者佐证，Skill 不伪造。

## 2. 自检清单（提交前逐条勾选）

- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] 空输入目录：退出码 0，`status=insufficient_evidence`，`pending_human` 列出缺口。
- [ ] 坏 JSON：捕获并写入 `errors`，继续处理其余材料。
- [ ] 坏编码/超限文件：写入 `degradations`，不崩溃。
- [ ] 缺 `--input/--output/--work`：默认指向 `/input`、`/app/output`、`/app/work`。
- [ ] 重复运行同一输入两次：`result.json` 除时间戳外内容一致（确定性排序、无随机数）。
- [ ] `result.json` 可 `json.load`，含 `case_id`、`output_contract` 全部键、`status/sources/uncertainty/change_log`。
- [ ] 主产物存在且格式合法（CSV 可解析、Markdown 可读、JSON 可载入）。
- [ ] 证据 `quote` 为材料逐字片段，`locator` 可定位。

## 3. 降级检查表

| 情形 | 行为 | 状态 |
| --- | --- | --- |
| 输入目录为空 | 写合法 `result.json`，列缺口 | `insufficient_evidence` |
| 坏 JSON / 坏编码 | 记录 `errors`/`degradations`，继续处理 | `partial` |
| 缺 `--input/--output/--work` | 使用默认路径 | — |
| 写盘失败 | 保留骨架，记 `errors` | `partial` |
| 场景处理异常 | 降级 `general_handoff`，记 `errors` | `partial` |
| 材料不足无法下结论 | 不编造，写 `pending_human`/`not_reported` | `insufficient_evidence` 或 `partial` |
| 缺软件 | 只用标准库；Python 不可用则停止并标注 | `input_error` |

## 4. 禁止事项

- 不伪造运行分数、耗时、DOI、引用或数值。
- 不生成示例答案填充正式产物。
- 不把不确定信息写死为确定结论。
- 不隐藏两个来源的不一致信息。
