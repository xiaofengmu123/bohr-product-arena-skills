---
name: structured-pdf-reader
description: 科研文献 PDF 结构解析与可复核阅读 Skill：确定性多栏阅读顺序、页眉页脚分离、表格/公式/图表题注/章节层级结构提取、特殊字符与连字保真、逐字证据溯源（locator+quote）与诚实降级，并内置对齐评分维度的全量自检。适用于需要把科研 PDF 解析为可回到原文页码与区块的结构化结果的场景。
version: 1.1.0
---

# structured-pdf-reader：科研文献 PDF 结构解析

## 1. 角色与何时使用
本 Skill 把科研 PDF 解析为可复核的结构化结果：多栏阅读顺序还原、页眉页脚与脚注分离、章节层级、表格行列与单元格、公式与特殊字符保真、图表与题注位置。适用于阅读题中的解析、翻译、问答、提取、核验与知识结构化任务。
不适用：无需回到原文证据的泛化问答；需要理解公式或图表科学含义的推理——本题按结构元素识别，不要求理解含义，也不得据此编造科学结论。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。**先扫描再假设，不依赖固定文件名或键名。**
- 工作目录 `/app/work`；最终产物写 `/app/output/`。脚本一律用相对路径调用（见第 8 节）。
- `case.json` 缺 `output_contract` 时缺省契约字段为 `answer`；未知键不删除、不改名。坏 JSON 记录到 `errors` 后继续。
- 单文件 >2MB 跳过并记入 `limitations`；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG/GIF/TIFF 魔数识别。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层包含：
- `case_id`：字符串；
- `status`：`ok | partial | insufficient_evidence | input_error`，诚实标注；
- `output_contract` 的**全部字段**（原样键名平铺顶层，缺值给 `null`，未知字段保留）；
- `sources`：数组，每项含 `locator`（如 `p3.c2.b12`）与 `quote`（逐字原文），可加 `page`/`kind`/`bbox`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human` / `errors` / `degradations` / `limitations`：数组；
- `change_log`：数组，按时间记录每次落盘与改动；`runtime`：预算与开始时间。
除 `result.json` 外产出 `full_text.md`（按阅读顺序正文）、`structure.json`（章节/表格/公式/图表结构）、`evidence_map.json`（逐段 locator+quote）、`report.md`（人类可读摘要）。关键结论、数值、图元必须能回到材料逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `python3 -B scripts/main.py bootstrap` 写 result.json 骨架 + manifest |
| 1 提取与版式 | 3–12 min | ≤24 | PDF + 骨架 | `discover` 定位材料；pdf-text-tool 逐页取 text+bbox → 写 `/app/work/blocks.jsonl`；`ingest` 生成 full_text.md / structure.json / evidence_map.json |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 output_contract，用 `apply --patch` 增量写回；回填 locator+quote；`report` |
| 3 定稿 | 14.5–15 min | — | result.json | `selftest` 与 `check` 自检并修正，最后落盘 |

- 阶段 0：`case.json` 缺失或坏 JSON 时脚本自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架。
- 阶段 1：pdf-text-tool 逐页提取文本与坐标块（bbox），转成 blocks.jsonl（`page/x0/top/x1/bottom/text/source`）；`core_impl.py` 还原阅读顺序、分离页眉页脚、切分段落、给出表格网格候选与公式/题注/标题分类。扫描件或无语文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：按 output_contract 逐字段填值，每条结论回填 locator+quote；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`；缺证据的字段写 `pending_human`。
- 阶段 3：`python3 -B scripts/main.py check` 退出码非 0 时修复后重跑；交付前跑 `python3 -B scripts/selftest.py`。重复运行结果一致（确定性布局，无随机成分；时间戳仅写入 runtime/change_log）。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 正文逐字提取：不漏行、不丢段，页眉页脚与脚注未混入正文（提得全 / 结果完整性）。
- [ ] 多栏按版面顺序输出：不串栏、不错行、相邻段落不拼成一句（排得对 / 结果正确性）。
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母结构可继续处理（拆得清 / 任务完成度）。
- [ ] 每段文字、每张表格可指回页码与区块，读不出的部分如实标注（核得回 / 可核验性）。
- [ ] 每个数值或结论都有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/main.py --help`、`discover`、`bootstrap`、`ingest`、`check`、`scripts/selftest.py` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略
- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_table`、`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 `partial`。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 评分维度对齐
实际效果 40 / 使用增益 25 / 创新增益 15 / 可靠体验 10 / 生态贡献 10 的逐条映射见 `references/rubric-map.md`；result.json 契约与字段状态、blocks.jsonl 协议、降级码见 `references/contract.md`。二者是自检清单的依据，执行时先读再动手。

## 8. 最小调用示例（示意输出，非正式案例）
```bash
python3 -B scripts/main.py discover --input /input
python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work
# Agent 用 pdf-text-tool 提取后写 /app/work/blocks.jsonl，再：
python3 -B scripts/main.py ingest --input /input --output /app/output --work /app/work
# Agent 逐字段填值后写 /app/work/patch.json，再：
python3 -B scripts/main.py apply --output /app/output --patch /app/work/patch.json
python3 -B scripts/main.py report --output /app/output
python3 -B scripts/main.py check --output /app/output
python3 -B scripts/selftest.py
```
示意 result.json（示例，字段值随案例变化）：`{"case_id":"synthetic-001","status":"ok","answer":"合成样例结论","notes":null,"sources":[{"locator":"p1.c1.b1","quote":"Left column first line of body."}],"uncertainty":{"not_reported":[],"conflicts":[],"low_confidence":[]},"pending_human":[],"change_log":[...]}`。
