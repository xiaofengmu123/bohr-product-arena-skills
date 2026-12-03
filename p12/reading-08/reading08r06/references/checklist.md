# 自检清单（逐条可勾选，对应评分维度）

交付前与每次案例运行后逐条核对。勾选 = 通过；未勾选 = 缺陷，须修复或在 `result.json` 的 `degradations` / `uncertainty` / `pending_human` 中如实标注，绝不编造。

## A. 实际效果（40 分：拆得细 / 对得上 / 追得回 / 读得懂）

- [ ] 每条断言是单主体+单关系+单客体原子句，并列/因果/转折已拆分（拆得细）。
- [ ] 条件、量词、比较参照保留在 `scope`，未混入 `text` 堆砌。
- [ ] 每条断言有 `evidence.quote`（逐字）与 `evidence.locator`（真实存在），且为最小充分片段（对得上）。
- [ ] `support_level` / `confidence` / `relation_type` 与证据强度一致，`not_reported` 未写成事实（对得上）。
- [ ] `source` 指向 `sources[].source_id`，来源元数据真实完整、去重正确（追得回）。
- [ ] `result.json` 合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。

## B. 使用增益（25 分：质量 / 效率 / 可验证）

- [ ] 相比整段塞字段，断言数与证据定位数明显增加，且逐条可复核。
- [ ] 证据语料由 `index` 一次性索引，人工无需重复回原文定位（效率）。
- [ ] `assemble` 从中间产物确定性合并，同输入两次运行逐字节一致（可验证）。

## C. 创新增益（15 分：中间表示与可复核）

- [ ] 已产出 `plan.json`（抽取计划）并据此推进，而非盲目抽取。
- [ ] 已产出 `figure_model.json`（图/表/公式题注、页码、渲染图），跨图表证据可追溯。
- [ ] 断言以 `work/assertions/*.jsonl` 分批写入，可回放、可 diff，任意最终字段能反推到原文。

## D. 可靠体验（10 分：调用 / 稳定 / 异常）

- [ ] `python3 -B scripts/main.py --help` 退出码 0。
- [ ] `discover → skeleton → index → figure-model → assemble → validate → report` 全链路可跑通。
- [ ] 空目录、坏 JSON、缺 `output_contract`、PDF 无文本层各跑一次，均有合法降级产物，进程不崩溃。
- [ ] `python3 -B scripts/selftest.py` 全部 PASS。

## E. 生态贡献（10 分：文档 / 复用 / 分享）

- [ ] `SKILL.md` 写清用途、适用条件、输入输出、预算、异常处理。
- [ ] 字段字典、受控词表、抽取脚本、检查清单齐备，他人可直接复用。
- [ ] 示意输出明确标注「示例」，未冒充正式案例结果。

## 最终硬性门槛

- [ ] `/app/output/result.json` 存在、可 `json.load`、含非空 `case_id` 与合法 `status`。
- [ ] 未编造任何数值、DOI、引用、运行分数或缺失的软件状态。
- [ ] 前 3 分钟内已落盘 `result.json` 骨架，之后只做增量改进（`change_log` 可证明）。
