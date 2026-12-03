# 自检清单（对应评分维度）

交付前与每次案例运行后逐条核对。勾选 = 通过；未勾选 = 缺陷，须修复或在 result.json 的 `degradations`/`uncertainty` 中如实标注。

## A. 实际效果（40 分）

- [ ] 每个断言都是单主体+单关系+单客体的原子句，复合句已拆分（拆得细）。
- [ ] 条件/限定/量词保留在 `scope`，比较类断言保留两臂与参照物。
- [ ] 每条断言有 `evidence.quote`（逐字）与 `evidence.locator`（真实存在，可回到页/段），证据为最小充分片段（对得上）。
- [ ] `support_level` 与 `confidence` 与证据强度一致，未把 `not_reported` 写成事实。
- [ ] 来源元数据真实且完整（title/authors/year/doi/version），去重正确（追得回）。
- [ ] result.json 为合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。

## B. 使用增益（25 分）

- [ ] 相比整段塞字段，断言数与证据定位数明显增加且可逐条复核。
- [ ] 证据语料由脚本一次性索引，人工无需重复回原文定位（效率）。
- [ ] `python3 -B scripts/selftest.py` 可复现验证质量与鲁棒性改善（增益可验证性）。

## C. 创新增益（15 分）

- [ ] 粒度判据（§3 field-dictionary）明确并实际执行。
- [ ] 关系类型与 support_level 受控词表（§4/§5）已映射，未用自由文本堆砌。
- [ ] 去重与合并规则已执行并在 `change_log` 留痕。
- [ ] 鲁棒性设计（原子写、确定性、最小合法 JSON 兜底）在降级场景中被实际触发并有记录。

## D. 可靠体验（10 分）

- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] `discover → skeleton → index → validate` 全链路可跑通，`run` 一键可用。
- [ ] 空目录、坏 JSON、缺 `output_contract`、超大文件、PDF 无文本层各跑一次，均有合法降级产物（status + errors/degradations），进程不崩溃。

## E. 生态贡献（10 分）

- [ ] SKILL.md 写清用途、适用条件、输入输出、异常处理。
- [ ] 字段字典、受控词表、抽取脚本、检查清单齐备，他人可直接复用。
- [ ] 示意输出明确标注「示例」，未冒充正式案例结果。

## 最终硬性门槛

- [ ] `/app/output/result.json` 存在、可 `json.load`、含 `case_id` 与 `status`。
- [ ] 未编造任何数值、DOI、引用、运行分数或缺失的软件状态。
- [ ] 重复运行主产物字节一致（剥离 `runtime` 墙钟字段后）。
