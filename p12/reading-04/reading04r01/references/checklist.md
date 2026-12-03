# 自检清单与降级表

交付前逐条勾选；对应评分维度：实际效果（任务完成度/正确性/完整性/可核验性）、使用增益、创新增益、可靠体验、生态贡献。

## 1. 逐条自检清单

- [ ] `result.json` 为合法 JSON，含 `case_id`、`status`、`workorder_id`、全部 output_contract 字段、`comparison_matrix`、`consistency`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`change_log`。
- [ ] `comparison_matrix.rows` 覆盖任务书列出的**全部**论文，不存在以单篇摘要冒充比较。
- [ ] 每个单元格标注 `source_document_id`，单位/数据集/指标口径随值记录。
- [ ] 覆盖字段组：对象、数据、方法、条件、指标、结论、局限（任务书自定义字段以任务书为准）。
- [ ] `evidence_map` 每个 `reported/source_conflict/noncomparable` 条目都有 `locator + paragraph_id + quote`（逐字原文）。
- [ ] 六维可比性 `task/metric/units/material/pollutant/budget` 逐维判定，`synthesis_decision.allowed` 与判定一致，不可比已写入 `excluded` 或 `noncomparable`。
- [ ] 一致性结论 `direction/strength/attribution` 齐备，冲突归因到 `sample/method/condition/metric/other`，归因附带证据。
- [ ] 证据状态五态齐全：`reported / not_reported / source_conflict / extraction_failed / noncomparable`。
- [ ] 未报告内容不编造；缺软件/缺数据写入 `limitations`，不伪造运行记录。
- [ ] 空输入、坏 JSON、缺输入、同一论文多版本、主题不相关、矛盾无法归因各能降级为合法结果。
- [ ] 交付前 `python3 -B scripts/bootstrap.py --help`、`scripts/align.py --help`、`scripts/selftest.py --help` 各退出码 0；`scripts/selftest.py --selftest` 与 `--verify` 各退出码 0。

## 2. 运行稳定性验证命令

```bash
python3 -B scripts/bootstrap.py --help
python3 -B scripts/align.py --help
python3 -B scripts/selftest.py --help
python3 -B scripts/selftest.py --selftest          # 空输入/坏JSON/缺输入/正常四场景
python3 -B scripts/selftest.py --verify --output /app/output/result.json
```

全部退出码为 0 方可交付；重复运行两次结果一致（脚本确定性，无随机成分）。

## 3. 降级表

| 场景 | status | 处置 |
|---|---|---|
| 输入目录为空 | insufficient_evidence | 写合法骨架，`not_reported` 列缺口，不编造 |
| workorder 缺失或坏 JSON | input_error | 记录 `errors`，仍写合法骨架 |
| 只有单篇论文 | insufficient_evidence | `synthesis_decision.allowed=false`，注明单篇摘要不满足比较 |
| PDF 加密 | partial | `limitations=encrypted`，标人工接管位置 |
| 无文字层扫描件 | partial | pdf-render-tool + ocr-tool，结果 `source=ocr`；OCR 不可用标 `missing_software` |
| 图片型表格/乱码字体 | partial | `limitations=image_table/garbled_font`，不猜测补齐 |
| 字段不可比 | partial | 标 `noncomparable`，写 `excluded`，不混池 |
| 结论矛盾且无法归因 | partial | 两侧证据都记录，`conflict_unattributed` 入 `pending_human` |
| 单文件 >2MB | partial | 跳过并记录 `degradations` |
| 写盘失败 | input_error | 落最小合法产物（case_id + status + limitations），不崩溃 |

## 4. 重复运行一致性

所有脚本无随机数、无时间依赖排序外内容（`change_log` 时间戳除外，属运行元信息）；同一输入两次运行的字段、矩阵、可比性、一致性结果必须一致。修改脚本后须重跑第 2 节全部命令。
