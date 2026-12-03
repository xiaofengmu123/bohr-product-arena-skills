---
name: sci-pdf-read-lite
description: 科研文献 PDF 的确定性解析与可复核阅读 Skill：多栏阅读顺序还原、章节/表格/公式/图表结构提取、逐字证据溯源（locator+quote）与诚实降级。用于把科研 PDF 解析为可回到原文页码与区块的结构化结果，覆盖阅读题中的解析、提取、问答、核验与知识结构化。当需要解析科研 PDF 并产出逐字可溯源结果时使用。
version: 1.0.0
---

# sci-pdf-read-lite：科研文献 PDF 解析（精简版）

## 1. 角色与何时使用
把一份科研 PDF 解析为**可复核的结构化结果**：按阅读顺序的正文、章节层级、表格/公式/图表题注、页眉页脚与脚注分离，且每个关键结论都能指回原文页码与区块。适用于阅读题的解析、翻译、问答、提取、核验与知识结构化任务。
不适用：无需原文证据的泛化问答；对公式/图表科学含义的推理（本题只按结构元素识别）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名，原样保留在 result.json 顶层。
- 脚本一律用相对路径调用：`python3 -B scripts/main.py <子命令> --input /input --output /app/output --work /app/work`。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层至少包含：
- `case_id`：字符串；`status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- `output_contract` 的**全部字段原样回填**（缺值给 `null`/`[]`，未知字段保留）；
- `artifacts`：主产物相对路径（`full_text.md`、`structure.json`、`reading_order.json` 等）；
- `sources`：数组，每项含 `locator`（如 `p3.c0.b05`，页码/栏/块）与 `quote`（逐字原文），可加 `page`/`type`；
- `uncertainty`：`not_reported` / `conflicts` / `low_confidence` 三个数组；冲突信息两项都记录并标 `source_conflict`；
- `pending_human`：需人工接管的位置；`change_log`：按时间记录每次落盘与改动；
- `errors` / `degradations` / `limitations` / `runtime`：异常、降级、局限与时间戳（均真实记录，不编造）。
- 除 result.json 外可产出 `full_text.md`、`structure.json`、`reading_order.json`；`result.json` 为硬性必需。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架（status=partial），之后只做增量改进，不许中途清空产物。**

| 阶段 | 时间窗 | 请求预算 | 动作 |
|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | 扫 `/input`，运行 `main.py bootstrap` 写骨架 + `manifest.json` |
| 1 提取与版式 | 3–12 min | ≤24 | 用 pdf-text-tool 逐页取文本+bbox，转 `blocks.jsonl`，运行 `main.py layout` 还原阅读顺序，产出 `full_text.md`/`structure.json` |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 按 `output_contract` 逐字段填值，每条结论回填 locator+quote，写 `report.md` |
| 3 定稿 | 14.5–15 min | — | 运行 `main.py verify` 自检并修正，最后落盘 |

- 阶段 0：读 `case.json` 与 `task.md`，识别材料；`case.json` 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：`blocks.jsonl` 每行 `{"page","x0","top","x1","bottom","text"}`（坐标单位一致即可）；`main.py layout` 按中心 x 聚类分栏、列优先排序、分离页眉页脚；扫描件/无语文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：字段四态齐全 `reported / not_reported / source_conflict / extraction_failed`；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- 每次落盘前更新 `change_log`；布局算法确定性、无随机成分，重复运行结果一致。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且合法；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 正文逐字提取：不漏行不丢段，页眉页脚与脚注未混入正文（提得全）。
- [ ] 多栏按版面顺序：不串栏、不错行、相邻段落不拼成一句（排得对）。
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母可继续处理（拆得清）。
- [ ] 每段文字、每张表格可指回页码与区块，读不出的部分如实标注（核得回）。
- [ ] 每个数值/结论都有 locator+逐字 quote；冲突来源都记录（可核验性）。
- [ ] 未报告内容不编造；缺软件/缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/selftest.py` 与 `main.py --help`、三个子命令 `--help` 退出码均为 0（运行稳定性）。

## 6. 降级策略
- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id+status+limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。
