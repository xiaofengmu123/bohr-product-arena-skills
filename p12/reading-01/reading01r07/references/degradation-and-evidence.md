# 证据溯源与降级规则

## 证据溯源（硬要求）
- 每个关键结论/数值/图元都必须有 `locator` + 逐字 `quote`。
- `quote` 必须逐字抄录原文（含标点与空格），不得转述或改写；无法逐字复制的符号如实标注 `low_confidence`。
- 冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 字段状态
- `reported`：有材料依据，回填 locator + quote。
- `not_reported`：材料未提供，写入 `uncertainty.not_reported`。
- `source_conflict`：两处来源不一致，写入 `uncertainty.conflicts` 并记录两处 locator。
- `extraction_failed` / `low_confidence`：提取失败或低置信，写入 `uncertainty.low_confidence` 与 `limitations`。

## 降级矩阵
| 场景 | status | 动作 |
|---|---|---|
| 空输入目录 | insufficient_evidence | 写合法 result，not_reported 列出缺口 |
| 坏 JSON / 坏编码 | input_error | errors 记录，继续处理其余材料 |
| 缺 case.json | insufficient_evidence | 按缺省契约 answer，limitations 记 missing_case_json |
| 文本材料 >2MB | partial | 只登记不读内容，limitations 记 oversized_text_material |
| PDF >100MB | partial | 记录 very_large_pdf，用逐页流式工具处理，不整体读入内存 |
| 缺 pdf-text-tool / ocr-tool | partial | limitations 记 missing_software，用可用部分降级 |
| 加密 PDF / 扫描件 / 图片表格 / 乱码字体 | partial | limitations 记 encrypted / scanned / image_table / garbled_font，标人工接管位置 |
| 写盘失败 | 降级 | 至少落 case_id + status + limitations，不崩溃 |

## 诚实原则
- 不编造数值、页码、DOI、引用；不伪造运行记录或软件状态。
- 读不出的部分写 `extraction_failed`，不靠猜补齐。
- 重复运行结果一致（确定性算法，无随机成分）。
