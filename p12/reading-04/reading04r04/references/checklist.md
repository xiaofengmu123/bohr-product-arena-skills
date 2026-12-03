# 交付前核验清单

本清单供阶段 3 定稿与人工复核使用，逐条对应评分维度。每跑完一个案例，逐条勾选并修复未通过项，再运行 `python3 -B scripts/selftest.py --selftest` 与 `python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json`。

## 1. 结构与契约（实际效果·完整性，可靠体验·调用易用）

- [ ] `/app/output/result.json` 存在且为合法 JSON（可 `json.load` 通过）。
- [ ] 顶层含 `case_id`（非空）、`status`（四态之一）、`comparison`、`sources`、`uncertainty`、`pending_human`、`limitations`、`change_log`。
- [ ] case.json `output_contract` 的**每一个键**都出现在 result.json 顶层，缺值给 `null`/`[]`，未知键未删除、未改名。
- [ ] 除 result.json 外，`report.md` 与 `comparison_matrix.json` 已产出。

## 2. 对得齐（实际效果·任务完成度）

- [ ] 所有文档用同一套 13 项共同字段，`common_fields` 在 comparison 中列出定义。
- [ ] 六项门控 task/metric/units/material/pollutant/budget 逐篇判定，可比池与非可比文档分离。
- [ ] 未做跨池合并；不同数据集/染料保持分离。

## 3. 填得准（实际效果·正确性）

- [ ] 每个单元格的取值来自它标注的那篇论文，`source_document_id` 与单元格一一对应。
- [ ] 数值格携带 `unit`，指标格携带口径，结论格携带 direction/strength。
- [ ] 结论方向与关系强度未被误读（positive/negative/mixed/neutral 与原文一致）。

## 4. 查得回（实际效果·可核验性）

- [ ] 每个 reported 格有 `quote` + `locator`/`paragraph_id`，他人能按记录回到原文位置复算。
- [ ] `sources` 数组覆盖全部 reported/low_confidence 格，逐字 quote 可读。
- [ ] 冲突双方 quote 都保留，`source_conflict` 标记明确。

## 5. 说得清（实际效果·正确性/完整性）

- [ ] 每个冲突项给出 candidate_attribution（样本/方法/条件/指标差异）。
- [ ] 无候选归因的冲突写入 `pending_human`，不强行归因。
- [ ] 未报告项写入 `uncertainty.not_reported`，低置信项写入 `uncertainty.low_confidence`。

## 6. 诚实性（可靠体验·异常处理）

- [ ] `status` 诚实：材料不足 → `insufficient_evidence`，坏 JSON → `input_error`，有冲突/缺口 → `partial`，否则 `ok`。
- [ ] 缺软件（OCR 等）、加密 PDF、扫描件、乱码字体、图片型表格分别写入 `limitations`。
- [ ] 无编造数值、引用或运行记录；未报告内容未写成事实。

## 7. 运行稳定性（可靠体验·运行稳定性）

- [ ] `python3 -B scripts/bootstrap.py --help`、`compare.py --help`、`selftest.py --help` 均退出码 0。
- [ ] `python3 -B scripts/selftest.py --selftest` 退出码 0（主链路 + 空输入 + 坏 JSON）。
- [ ] 同一输入重复运行两次，result.json 结构一致（确定性布局）。

## 8. 复用（生态贡献·资源可复用性）

- [ ] 字段字典与脚本 `COMMON_FIELDS` 一致。
- [ ] 新论文只需新增 extractions 文件并重跑 compare.py，无需重做全表。
- [ ] 脚本仅依赖 Python 标准库，Python 3.8+ 可运行。
