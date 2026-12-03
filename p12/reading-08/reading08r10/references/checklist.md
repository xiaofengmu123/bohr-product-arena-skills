# 自检清单（对应评分维度）

交付前与每次案例运行后逐条核对。勾选 = 通过；未勾选 = 缺陷，须修复或在 result.json 的 `degradations`/`uncertainty` 中如实标注。

## A. 实际效果（40 分：拆得细 / 对得上 / 追得回 / 读得懂）

- [ ] 任务完成度：确实把论文段落拆成一条条可独立判真伪的科研断言，而不是把整段摘要塞进一个字段。
- [ ] 结果正确性：断言忠实于原文，主体与关系方向准确，证据片段真正支撑该断言，来源元数据真实。
- [ ] 结果完整性：覆盖题面要求的结构层次与字段——断言、主体与关系、证据片段、证据位置、来源元数据、置信度依据、标识符齐全。
- [ ] 结果可核验：他人能按记录回到原文，逐条确认断言、证据片段与来源。
- [ ] 每条断言单主体+单关系+单客体；条件/量词保留在 `scope`。
- [ ] 每条断言有 `evidence.quote`（逐字）与 `locator`（真实存在），证据为最小充分片段。
- [ ] `support_level` 与 `confidence` 与证据强度一致，未把 `not_reported` 写成事实。
- [ ] result.json 合法，含 `case_id` + 契约全部字段 + 标准主结构 + `status/sources/uncertainty/change_log`。

## B. 使用增益（25 分：质量 / 效率 / 可验证）

- [ ] 相比整段塞字段，断言数与证据定位数明显增加且可逐条复核。
- [ ] 证据语料由脚本一次性索引并反向定位 quote，人工无需重复回原文定位。
- [ ] 运行两次结果一致（确定性：除时间戳外一致），可复现。

## C. 创新增益（15 分：新增能力 / 方法改进 / 创新证据）

- [ ] plan 中间表示把契约解析与断言 schema 解耦，任意契约下都不丢标准主结构。
- [ ] 证据 locator 由脚本反向定位 + `locator_verified` 校验，而非人工声明。
- [ ] 关系类型受控词表、support_level/confidence 一致性 lint、去重与冲突合并规则已实现并在 `change_log` 留痕。

## D. 可靠体验（10 分：调用 / 稳定 / 异常）

- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] `discover → plan → skeleton → index → extract → validate → finalize` 全链路可跑通。
- [ ] 空目录、坏 JSON、缺 `output_contract`、超限文件、PDF 无文本层各跑一次，均有合法降级产物（status + errors/degradations），进程不崩溃。
- [ ] `scripts/selftest.py` 退出码 0。

## E. 生态贡献（10 分：文档 / 复用 / 分享）

- [ ] SKILL.md 写清用途、适用条件、输入输出、时间预算、异常处理。
- [ ] 字段字典、受控词表、抽取脚本、检查清单齐备，他人可直接复用。
- [ ] 示意输出明确标注「示例」，未冒充正式案例结果。

## 最终硬性门槛

- [ ] `/app/output/result.json` 存在、可 `json.load`、含 `case_id` 与 `status`。
- [ ] 未编造任何数值、DOI、引用、运行分数或缺失的软件状态。
