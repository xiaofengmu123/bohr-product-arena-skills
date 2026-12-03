# 证据溯源格式与降级词表

本文规范 `sci-repro-verify` 的证据定位、字段状态与降级标注，保证结果可复核、失败可解释。

## 1. locator 格式

- PDF：`p{页码}.col{栏}.b{块序号}`，如 `p3.col2.b12`；无栏信息时用 `p3.b12`。
- 文本材料：`materials/<相对路径>#p{页}` 或 `#L{行}`，如 `materials/paper.md#p3`。
- 结构化字段：`case.json.fields.<键>` 或 `work/structure.json.tables[0]`。
- 代码：`repo@<commit>:<路径>:<行号>`；无 commit 时标 `repo=<url>` 与文件行，不编造 commit。
- `quote` 必须是逐字原文，禁止转述；`page`/`type` 可选。每个 `sources` 项必须同时有 `locator` 与 `quote`。

## 2. 字段状态（field_status）

| 状态 | 含义 | 使用条件 |
|---|---|---|
| `reported` | 有逐字证据 | 填值同时给 locator + quote |
| `not_reported` | 材料未报告 | 不编造数值，登记到 `uncertainty.not_reported` |
| `source_conflict` | 两来源冲突 | 两项都记录，标 `uncertainty.conflicts` |
| `extraction_failed` | 读不出 | 扫描件/乱码/图片表格，标 `limitations` |

初始为 `pending`；定稿前所有契约字段必须落到上述四态之一（`insufficient_evidence`/`input_error` 场景除外）。

## 3. 不确定与待人工

- `uncertainty.not_reported`：材料缺、口径不明、数据需申请。
- `uncertainty.conflicts`：两个来源数值/结论不一致（含 `source_conflict` 的字段）。
- `uncertainty.low_confidence`：只有摘要/图表无精确值、OCR 低置信、单一来源未经交叉。
- `pending_human`：需要人工接管或确认的条目，写明接管位置与原因。

## 4. 降级与 limitations 词表

| 标记 | 含义 |
|---|---|
| `encrypted` | 加密 PDF，无法提取 |
| `scanned` | 无文字层扫描件，需 OCR |
| `image_table` | 表格为图片，行列需人工/OCR |
| `garbled_font` | 字体乱码，特殊字符不可信 |
| `missing_software` | pdftotext/OCR/编译器不可用 |
| `missing_repo` / `missing_data` | 原始仓库/数据缺失，明确保留 |
| `license_unclear` | 许可证未声明或存疑 |
| `oversize` | 单文件 >2MB，已跳过 |

缺软件/缺数据时如实标注，不伪造运行记录；用可用部分继续，诚实降级为 `partial`。

## 5. 诚实性红线

- 不虚构引用、DOI、数值、commit、日志或运行结果。
- 组织方合成试验不是原作者代码、物理实验或全量 PMLB 复现，结论中必须保留此边界。
- 冲突不静默择一；未报告不补造；读不出标 `extraction_failed`，并给出人工接管位置。
