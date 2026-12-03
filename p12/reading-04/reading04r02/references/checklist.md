# 自检清单与降级映射（checklist）

交付前逐条勾选；每条对应评分维度中的一个考察点。

## 1. 自检清单

- [ ] `result.json` 存在且为合法 JSON；含 `case_id`、`status`、全部 output_contract 字段、`comparison_matrix`、`comparability`、`consistency`、`sources`、`uncertainty`、`pending_human`、`change_log`。
- [ ] 每篇论文成一行、每个统一字段成一列，所有论文落到同一套字段定义（对得齐）。
- [ ] 每个单元格取值来自它标注的那篇论文，`unit`/`dataset`/`metric_def` 随值记录（填得准）。
- [ ] 结论一致/部分一致/冲突有判定，冲突归因到 sample/method/condition/metric（说得清）。
- [ ] 每个单元格可回溯到 `source_document_id + paragraph_id + page + locator + quote`（查得回）。
- [ ] 六项可比性逐项判定；不可比/未报告项保留，不混池不同数据集或染料（可比性）。
- [ ] 字段状态四态齐全：`reported / not_reported / source_conflict / extraction_failed`。
- [ ] 未报告内容不编造；缺数据/缺软件写入 `limitations`，不伪造运行记录。
- [ ] 空输入、坏 JSON、缺 workorder、缺 PDF 各能降级为合法结果。
- [ ] `python3 -B scripts/bootstrap.py --help`、`verify.py --help`、`selftest.py` 全部退出码 0。

## 2. 异常 → 处置映射

| 场景 | status | limitations 标记 | 动作 |
|---|---|---|---|
| 空输入目录 | `insufficient_evidence` | `missing_corpus` | 写合法骨架，列出缺口 |
| 坏 JSON / 坏编码 | `input_error` | `bad_json` | 记 `errors`/`degradations`，继续处理其余材料 |
| 缺 workorder/论文清单 | `insufficient_evidence` | `missing_paper_list` | 不编造论文，矩阵留空 |
| 加密 PDF | `partial` | `encrypted` | 记录人工接管位置 |
| 扫描件无文字层 | `partial` | `scanned` | pdf-render-tool + ocr-tool，标 `source=ocr` |
| 图片型表格 | `partial` | `image_table` | 人工接管，不猜测补齐 |
| 乱码字体 | `partial` | `garbled_font` | 保留原文，标低置信 |
| 缺 OCR 软件 | `partial` | `missing_software` | 用 pdf-text-tool 可用部分 |
| 同一论文多版本 | `partial` | `version_conflict` | 以 workorder id 为准，标 `source_conflict` |
| 结论矛盾且无法归因 | `partial` | `unresolved_conflict` | 记 `uncertainty.conflicts` |
| 写盘失败 | `input_error` | `write_failed` | 降级最小合法产物 |

## 3. 不得编造清单

- 不虚构 DOI、数值、指标、结论、运行记录。
- 材料缺失写 `not_reported` 或 `pending_human`，不填充示例值。
- 正式测试案例、白板、预生成答案一律不提交。
