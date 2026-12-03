# 自检清单与降级矩阵

交付前与每次案例运行后逐条核对。勾选=通过；未勾选=缺陷，须修复或在 result.json 的 `degradations`/`uncertainty` 中如实标注。

## A. 实际效果（拆得细 / 对得上 / 追得回 / 读得懂）

- [ ] 每个断言是单主体+单关系+单客体的原子句，复合句已拆分（拆得细）。
- [ ] 条件/限定/量词保留在 `scope`，比较类断言保留两臂与参照物。
- [ ] 每条断言有 `evidence.quote`（逐字）与 `evidence.locator`（真实存在），证据为最小充分片段（对得上）。
- [ ] `support_level` 与 `confidence` 与证据强度一致，未把 `not_reported` 写成事实。
- [ ] `source` 元数据真实完整（title/authors/year/doi/version），去重正确（追得回）。
- [ ] result.json 合法，含 case_id+契约全部字段+status/sources/uncertainty/change_log（读得懂）。

## B. 使用增益（质量 / 效率 / 可验证）

- [ ] 相比整段塞字段，断言数与证据定位数明显增加且可逐条复核。
- [ ] 证据语料由脚本一次性索引（`work/evidence_corpus.jsonl`），人工无需重复回原文定位（效率）。
- [ ] 运行两次结果一致（除 change_log 时间戳外），无随机、可复现。

## C. 创新增益（新增能力 / 方法改进 / 创新证据）

- [ ] 粒度判据（field-dictionary §8.1）已实际执行。
- [ ] 最小充分性判据（§8.2）已执行。
- [ ] relation_type/support_level/evidence_type 受控词表已映射，未用自由文本堆砌。
- [ ] 去重与合并规则（§8.3）已执行并在 `change_log` 留痕。

## D. 可靠体验（调用 / 稳定 / 异常）

- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] `discover → skeleton → index → validate` 全链路可跑通。
- [ ] `python3 -B scripts/selftest.py` 全部通过。
- [ ] 空目录、坏 JSON、缺 `output_contract`、PDF 无文本层各跑一次，均有合法降级产物（status + errors/degradations），进程不崩溃。

## E. 生态贡献（文档 / 复用 / 分享）

- [ ] SKILL.md 写清用途、适用条件、输入输出、异常处理。
- [ ] 字段字典、受控词表、抽取脚本、检查清单齐备，他人可直接复用。
- [ ] 20 条断言样例明确标注「示例」，未冒充正式案例结果。

## 降级矩阵

| 场景 | status | 处置 |
|---|---|---|
| 材料为空 | `insufficient_evidence` | `pending_human` 列缺口，退出码 0 |
| case.json 缺失/坏 JSON | `input_error` | case_id=`unknown`，`errors` 记录原因 |
| 缺 output_contract | `partial` | 回退 assertions/evidence_map/answer_summary，`degradations` 注明 |
| PDF 无文本层/OCR 失败 | `partial` | `degradations` 记录，建议人工，不硬编数字 |
| 找不到支撑片段 | `partial` | 断言保留，`support_level=unsupported`/`not_reported` |
| 证据冲突 | `partial` | 双方保留并标 `source_conflict` |
| 写盘失败 | `input_error` | 降级最小合法 JSON（case_id+status+errors） |

## 最终硬性门槛

- [ ] `/app/output/result.json` 存在、可 `json.load`、含 `case_id` 与 `status`。
- [ ] 未编造任何数值、DOI、引用、运行分数或缺失的软件状态。
