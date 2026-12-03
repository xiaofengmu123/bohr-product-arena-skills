# 自检清单（交付与每次案例运行后逐条核对）

勾选 = 通过；未勾选 = 缺陷，须修复或在 `result.json` 的 `degradations`/`uncertainty` 中如实标注。`python3 -B scripts/selftest.py` 可自动核验 A/D/E 中的机械项。

## A. 实际效果（40 分）

- [ ] 每条断言是单主体+单关系+单客体原子句，并列/因果/比较双臂已拆分（拆得细）。
- [ ] 条件、限定、量词、种群/实验条件保留在 `scope`，未丢失（拆得细）。
- [ ] 每条断言 `evidence.quote` 逐字、`evidence.locator` 真实存在、`quote_verified=true`（对得上）。
- [ ] 证据为最小充分片段，直接证据优先，间接推理已在 `notes` 写明（对得上）。
- [ ] `support_level`/`confidence` 与证据强度一致，`not_reported` 未被写成事实（对得上）。
- [ ] `source_id` 指到 `sources` 条目，title/authors/year/doi/version 与材料一致、无编造（追得回）。
- [ ] 覆盖断言、主体/关系/客体、证据片段、位置、来源元数据、置信度依据、标识符全部字段（追得回）。
- [ ] `result.json` 合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。

## B. 使用增益（25 分）

- [ ] 相比基础 Agent 整段塞字段，断言数量与逐条证据定位显著增加，且每条可复核。
- [ ] 证据语料与候选断言由脚本一次性索引，人工无需重复回原文定位（效率）。
- [ ] 增益可验证：`selftest.py` 用同一输入跑基础骨架与完整流程并输出对照（增益可验证性）。

## C. 创新增益（15 分）

- [ ] 原子性判据（field-dictionary §6）已实际执行，复合句确实被拆分。
- [ ] 关系受控词表（§3）已映射，未用自由文本堆砌 relation。
- [ ] 去重与合并规则（§8）已执行并在 `change_log` 留痕 `merged_duplicates` / `source_conflict`。
- [ ] `quote_verified` 由 `finalize` 自动核验，未核验/不支持项进入 `uncertainty`（新增能力）。

## D. 可靠体验（10 分）

- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] `discover → skeleton → index → extract → finalize → validate` 全链路可跑通。
- [ ] `python3 -B scripts/selftest.py` 退出码 0（含两次运行结果一致、空目录、坏 JSON、缺契约、坏编码、PDF 无文本层）。
- [ ] 异常场景均有合法降级产物，进程不崩溃、不编造数值或缺失软件状态。

## E. 生态贡献（10 分）

- [ ] `SKILL.md` 写清用途、适用条件、输入输出、异常处理、预算。
- [ ] 字段字典、受控词表、抽取/核验脚本、检查清单齐备，可独立复用。
- [ ] 示例输出明确标注「示例」，未冒充正式案例结果。

## 最终硬门槛

- [ ] `/app/output/result.json` 存在、可 `json.load`、含 `case_id` 与 `status`。
- [ ] 未编造任何数值、DOI、引用、运行分数或缺失的软件状态。
- [ ] 同一输入重复运行结果字节级一致（确定性）。
