# 证据溯源与降级规则（evidence-and-degradation）

本文约定 result.json 的证据字段与诚实降级边界，供 Agent 在阶段 2–4 使用，也用于交付前自检。

## 1. 证据溯源（sources）
- 每条关键结论、每个符号定义、每步推导、每次数值代入，都必须有 `locator + quote`。
- `locator` 形式：
  - XML 公式：`<file>#<source_id>`，如 `source-formulas.xml#eq3`；
  - PDF 正文：`p<page>.col<col>.b<block>` 或 `p<page>`，如 `p3.col2.b12`；
  - 表格/图：`<file>#<table_id>` / `figure <n>`，如 `publisher-source.xml#table1`。
- `quote` 必须为材料中的**逐字原文**（公式可为其还原后的 LaTeX，但需注明 `type=latex`）。
- 冲突信息不隐藏：同一符号/指标两处不一致时，两处都记录并标 `source_conflict`，写入 `uncertainty.conflicts`。

## 2. uncertainty 与 pending_human
- `uncertainty.not_reported`：材料未报告的项（缺定义、缺单位、缺数值），绝不填 0 或猜测。
- `uncertainty.conflicts`：来源冲突项，附两侧 locator+quote。
- `uncertainty.low_confidence`：可识别但置信低的项（OCR 模糊、符号多义、公式截断）。
- `pending_human`：需要人工接管的项（加密 PDF、扫描件、歧义符号、代入无解、需补充的边界条件），每项写清「位置 + 缺什么 + 建议动作」。

## 3. 字段状态四态
- `reported`：有材料证据支撑，含 locator+quote。
- `not_reported`：材料未报告。
- `source_conflict`：多来源冲突。
- `extraction_failed`：材料存在但无法提取（加密/扫描/乱码/超限）。

## 4. 降级策略（诚实优先）
| 场景 | 处置 |
|---|---|
| 缺 PDF / 材料不足 | `status=insufficient_evidence`，缺口写入 `not_reported` |
| 缺 MathML/XML（如 C02 无公式表示） | 可核验的明确指标与条件照常核验；缺失对象的推导/复算标 `partial` 或 `insufficient_evidence`；**不得反推公式、不得把未知填 0** |
| 坏 JSON / 坏编码 | 捕获记入 `errors`/`degradations`，继续处理其余材料 |
| 单文件 >2MB | 跳过并记录 `limitations=too_large` |
| 加密 PDF / 无文字层扫描件 / 图片型公式 / 乱码字体 | 分别标 `encrypted` / `scanned` / `image_formula` / `garbled_font`，不猜测补齐 |
| 符号多义 / 单位缺失 / 代入无解 | 标 `ambiguous_symbol` / `missing_unit` / `no_solution`，写 `pending_human` |
| 缺软件（OCR 等） | 标 `missing_software`，用 pdf-text-tool 可用部分，降级为 `partial` |
| 写盘失败 | 降级为最小合法产物（至少 `case_id + status + limitations`），不让进程崩溃 |

## 5. 增量落盘与自检
- 前 3 分钟 `bootstrap.py` 先落盘 result.json 骨架 + `plan.json` + `manifest.json`；之后每次改动只做增量并追加 `change_log`（含 `t/step/detail`）。
- 任何中途异常都不允许留下空产物：骨架已存在，异常只做增量标注。
- 交付前运行 `python3 -B scripts/selftest.py --output /app/output`，退出码 0 才视为定稿；非 0 时按 FAIL 项逐条修复后重跑。

## 6. 不编造清单（红线）
不虚构 DOI、引用、数值、公式、运行记录、软件状态；未报告的写 `not_reported`；缺软件写 `missing_software`；结果文件只记录真实执行的动作与产物。
