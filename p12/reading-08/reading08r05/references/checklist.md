# 自检清单（对应评分维度）

交付前逐条核对；未勾选即缺陷，须修复或如实写入 `degradations`/`uncertainty`。运行 `python3 -B scripts/selftest.py` 做机器自检。

## A. 实际效果（40 分）

- [ ] 断言是单主体+单关系+单客体的原子句，复合句已拆分（拆得细）。
- [ ] 条件/限定/量词保留在 `scope`；比较类断言保留两臂与参照物。
- [ ] 每条断言有 `evidence.quote`（逐字）与 `evidence.locator`（真实存在），证据为最小充分片段（对得上）。
- [ ] `support_level`/`confidence` 与证据强度一致；`not_reported` 未被写成事实。
- [ ] 来源元数据真实且去重正确；缺失 DOI/年份留 null，不编造（追得回）。
- [ ] result.json 为合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。

## B. 使用增益（25 分）

- [ ] 相比整段塞字段，断言数与证据定位数明显增加且可逐条复核。
- [ ] 证据语料由 `index` 一次性索引，抽取阶段只读 `corpus` 摘要，无需反复回原文定位。
- [ ] `selftest.py` 的确定性用例通过：同一草稿两次 merge，断言内容与 ID 一致。

## C. 创新增益（15 分）

- [ ] 粒度判据（field-dictionary §6）已实际执行。
- [ ] 关系类型受控词表（§5）已映射，未用自由文本堆砌。
- [ ] 逐字引文校验（`verify_quote`）已执行，错误引文标 `quote_unverified`。
- [ ] 契约字段语义自动映射（`semantic_map`）已留痕于 `change_log`。

## D. 可靠体验（10 分）

- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] `discover → skeleton → index → merge → validate` 全链路可跑通。
- [ ] 空目录、坏 JSON、缺 `output_contract`、扫描版 PDF 各跑一次，均有合法降级产物且进程不崩溃。

## E. 生态贡献（10 分）

- [ ] SKILL.md 写清用途、适用条件、输入输出、异常处理。
- [ ] 字段字典、受控词表、抽取脚本、检查清单齐备，他人可直接复用。
- [ ] 所有示意输出明确标注「示例」，未冒充正式案例结果。

## 最终硬性门槛

- [ ] `/app/output/result.json` 存在、可 `json.load`、含 `case_id` 与 `status`。
- [ ] 未编造任何数值、DOI、引用、运行分数或缺失的软件状态。
- [ ] 前 3 分钟（T+180s 内）已落盘一版 partial 骨架；后续只做增量改进。
