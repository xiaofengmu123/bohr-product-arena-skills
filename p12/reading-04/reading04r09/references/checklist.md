# 自检清单与失败处置

交付前逐条勾选；每项对应评分维度，任何一项不过都先修复再提交。

## 1. 逐条自检（对照评分维度）

### 调用与易用（3 分）
- [ ] `SKILL.md` frontmatter 含 `name` / `description` / `version`，正文 ≤180 行。
- [ ] 脚本用相对路径调用，`python3 scripts/main.py --help` 退出码 0。
- [ ] 按 §7 最小调用示例可独立完成一次比较（bootstrap → 填表 → verify → finalize）。

### 运行稳定性（4 分）
- [ ] `python3 scripts/selftest.py` 全部 PASS，退出码 0。
- [ ] 同一输入两次 bootstrap 产物逐字节一致（确定性，无随机成分）。
- [ ] 不同主题/篇幅/版式下字段口径稳定：字段 key 不变，取值规则不变。

### 异常处理（3 分）
- [ ] 空输入目录 → `insufficient_evidence`，退出码 0，不抛异常。
- [ ] 坏 JSON / 坏编码 → 记入 `errors`/`degradations`，继续处理其余材料。
- [ ] 缺 `case.json` / 缺 `output_contract` → 缺省契约 `answer`，仍写合法骨架。
- [ ] 缺软件（OCR）→ 标 `missing_software`，用 pdf-text-tool 可用部分，诚实 `partial`。

### 实际效果（40 分）
- [ ] 字段组覆盖 12 字段，逐篇落到同一套定义（对得齐）。
- [ ] 每个单元格取值只来自标注论文，单位/口径随值记录（填得准）。
- [ ] 六维可比性逐项判定，不可比/未报告保留（对得齐）。
- [ ] 结论一致性 verdict 明确，冲突归因到样本/方法/条件/指标（说得清）。
- [ ] 每个关键值有 `locator` + 逐字 `quote`，可复算抽样核对（查得回）。

### 诚实性
- [ ] 未报告不编造，写 `not_reported` + 进 `uncertainty.not_reported`。
- [ ] 冲突两项都记录，标 `source_conflict` + 进 `uncertainty.conflicts`。
- [ ] 缺软件/缺数据写 `limitations`，不伪造运行记录与基准分数。

## 2. 失败处置对照表

| 场景 | status | 处置 |
|-|-|-|
| 空输入目录 | `insufficient_evidence` | `not_reported` 列出缺口，不编造章节与数值。 |
| 坏 JSON / 坏编码 | `input_error` | 记 `errors`/`degradations`，继续处理其余材料。 |
| 缺 PDF / 材料不足 | `insufficient_evidence` | 不生成比较矩阵，`limitations` 说明缺什么。 |
| PDF 解析失败 / 加密 | `partial` | `limitations: encrypted`，用可用部分，标人工接管位置。 |
| 无文字层扫描件 | `partial` | 走 pdf-render + OCR，`type=ocr`，读不出标 `extraction_failed`。 |
| 图片型表格 / 乱码字体 | `partial` | `limitations: image_table` / `garbled_font`，不猜测补齐。 |
| 缺 OCR 软件 | `partial` | `limitations: missing_software`，保留可提取部分。 |
| 论文主题不相关 | `partial` | 仍按统一字段填表，`conclusion` 标 `not_comparable`。 |
| 同一论文多版本 | 合并 | 合并为 1 条，`sources` 保留两版本定位，`degradations` 注明。 |
| 结论矛盾且无法归因 | `partial` | 进 `consistency.conflicts` + `pending_human`，不强行择一。 |
| 写盘失败 | 最小产物 | 至少 `case_id + status + limitations`，不让进程崩溃。 |

## 3. 交付物核对

- [ ] `result.json` 为合法 JSON，含 `case_id`、`status`、全部 `output_contract` 字段、`comparison`、`sources`、`uncertainty`、`pending_human`、`change_log`、`runtime`。
- [ ] `report.md` 人类可读，可打开复核。
- [ ] `comparison_matrix.csv` UTF-8-SIG，Excel 可打开，表头 10 列。
- [ ] 无示例答案冒充正式结果；示意输出已标注"示意"。
