# 自检清单（对应评分维度）

交付前与每次案例运行后逐条核对；勾选=通过，未勾选=缺陷，须修复或在 `result.json` 的 `degradations`/`uncertainty` 中如实标注。

## A. 实际效果（拆得细 / 对得上 / 追得回 / 读得懂）

- [ ] 每条断言是「单主体 + 单关系 + 单对象」原子句，复合句已拆分（拆得细）。
- [ ] 条件、限定、量词保留在 `scope`；比较类保留两臂与参照物。
- [ ] 每条断言有 `evidence.quote`（逐字）与 `evidence.locator`（真实存在），证据为最小充分片段（对得上）。
- [ ] `support_level` 与 `confidence` 与证据强度一致；`not_reported` 未被写成事实。
- [ ] 来源元数据真实（title/authors/year/doi/version），去重正确（追得回）。
- [ ] `result.json` 为合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。

## B. 使用增益（质量 / 效率 / 可验证）

- [ ] 相比整段塞字段，断言数与证据定位数明显增加且可逐条复核。
- [ ] 证据语料由 `index` 一次生成，抽取时直接引用 locator，无需重复回原文定位（效率）。
- [ ] 去重用内容哈希，运行两次结果一致（确定性、无随机）。

## C. 创新增益（新增能力 / 方法改进 / 创新证据）

- [ ] 阶段预算表（`work/budget.json`）已生成并逐阶段登记 `phase_log.jsonl`。
- [ ] 早落盘闸门生效：T+0 即写盘 partial 结果，之后只增量 `merge`，任何中断不丢合法产物。
- [ ] `merge` 已自动逐字核验 quote 并回填 `verified/span`，未命中项进 `uncertainty` 而非静默通过。
- [ ] 关系类型、支撑级别、证据类型均用受控词表，未用自由文本堆砌。

## D. 可靠体验（调用 / 稳定 / 异常）

- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] `discover → skeleton → index → merge → finalize → validate` 全链路可跑通。
- [ ] `python3 -B scripts/selftest.py` 全绿：空目录、坏 JSON、缺契约、正常案例四类场景。
- [ ] PDF 无文本层时记 `degradations` 并指示用平台 `pdf-text-tool` 后重跑 `index`，不硬编数字。

## E. 生态贡献（文档 / 复用 / 分享）

- [ ] `SKILL.md` 写清用途、适用条件、输入输出、时间预算、异常处理。
- [ ] 字段字典、受控词表、抽取脚本、检查清单齐备，他人可直接复用。
- [ ] 示意输出明确标注「示例」，未冒充正式案例结果。

## 最终硬性门槛

- [ ] `/app/output/result.json` 存在、可 `json.load`、含 `case_id` 与 `status`。
- [ ] 未编造任何数值、DOI、引用、运行分数或缺失的软件状态。
