---
name: sci-pdf-contract-reader
description: 科研文献 PDF 契约驱动解析 Skill：按 output_contract 逐字段收敛、多栏阅读顺序还原、章节/表格/公式/图表结构提取、locator+逐字 quote 证据溯源、field_states 状态机与 change_log 全程记录、诚实降级。当需要把科研 PDF 解析为可回到原文页码与区块的结构化结果时使用。
version: 2.0.0
---

# sci-pdf-contract-reader：科研 PDF 契约驱动解析

## 1. 角色与何时使用

本 Skill 把一份科研 PDF 解析为可复核的结构化结果：多栏阅读顺序还原、章节层级、表格行列与单元格归属、公式与特殊字符保真、图表题注位置、页眉页脚与脚注分离，并把每个关键结论绑定到 `locator + 逐字 quote` 证据。适用于阅读题中的解析、翻译、问答、提取、核验与知识结构化任务。

不适用：无需回到原文证据的泛化问答；需要理解公式或图表科学含义的推理（本题只按结构元素识别，不要求理解含义）。

核心设计取舍：**契约驱动 + 字段状态机 + 全程 change_log**。`output_contract` 是唯一事实源，`result.json` 顶层键与契约逐一对齐，每个字段独立走 `reported / not_reported / source_conflict / extraction_failed` 四态，任何落盘都追加一条 change_log。这与"先出全文再补字段"的写法不同：字段收敛进度可机检、可追溯，缺失与冲突不会被静默覆盖。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`（本次案例任务说明）；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- **先扫描 `/input` 发现文件，不假设固定文件名或键名**。PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别，材料按扩展名与内容识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- `case.json` 缺 `output_contract` 时，缺省契约字段为 `answer`；契约里的未知键一律保留、不改名、不删除。
- 脚本用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层字段如下：

- `case_id`：字符串，取自 `case.json`；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- **`output_contract` 的全部字段**（原样键名，顶层级联；缺值给 `null`，数组字段给 `[]`，对象字段给 `{}`）；
- `field_states`：对象，逐字段记录 `state / value_type / locators / quotes / note`，键集合与契约严格一致；
- `sources`：数组，每项含 `locator`（如 `p3.col1.b12`、`p4.t2.r3c2`、`p5.eq3`）与 `quote`（逐字原文），可加 `page`/`type`/`normalized`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：需要人工接管的位置数组（如加密页、扫描页、图片型表格页码）；
- `errors` / `degradations` / `limitations`：异常、降级与限制记录；
- `change_log`：数组，按时间记录每次落盘（`action/field/status/detail`），首条为 `init`；
- `runtime`：记录预算与起止时间。

除 `result.json` 外可产出 `report.md`（人类可读摘要）、`full_text.md`（按阅读顺序正文）、`structure.json`（章节/表格/公式/图表）等可编辑产物；`result.json` 为硬性必需。字段四态规则：有逐字证据且无冲突 → `reported`；材料未提及 → `not_reported`；两处来源不一致 → 两项都记录并标 `source_conflict`；提取器读不出 → `extraction_failed`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 `status=partial` 的 result.json 骨架，之后只做增量改进，任何异常都不得留空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `scripts/bootstrap.py` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 提取与版式 | 3–12 min | ≤24 | PDF + 骨架 | pdf-text-tool 逐页取文本块 → 转 blocks.jsonl → `scripts/layout.py` 出 `full_text.md`、`structure.json` |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填契约、绑 locator+quote、写 `report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | `scripts/verify.py` 自检并修正，最后落盘 |

- **阶段 0**：读 `case.json` 与 `task.md`，运行 `python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`；坏 JSON、缺文件时脚本自动降级为 `input_error` / `insufficient_evidence`，仍写合法骨架。
- **阶段 1**：用 pdf-text-tool 逐页提取文本与 bbox，归一化为 blocks.jsonl（每行 `{"page":int,"x0":float,"top":float,"x1":float,"bottom":float,"text":str}`，坐标原点左上、y 向下、`top<bottom`），运行 `python3 -B scripts/layout.py --work /app/work --blocks /app/work/blocks.jsonl --output /app/output` 还原阅读顺序、分离页眉页脚、识别章节/表格/公式/图表。扫描件或无文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr` 并入 blocks.jsonl。
- **阶段 2**：按 `output_contract` 逐字段填值，用 `python3 -B scripts/bootstrap.py --record --input /input --output /app/output --work /app/work --field '<json>'` 落字段，脚本自动更新 `field_states` 并追加 `change_log`；未报告写 `not_reported`，冲突写 `source_conflict`（两源都留），低置信写 `low_confidence`。
- **阶段 3**：`python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json`；退出码非 0 时逐条修复后重跑，直到通过。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性布局，无随机成分，时间戳除外）。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部契约字段、field_states、sources、uncertainty、pending_human、change_log、runtime（调用与易用）。
- [ ] 契约字段逐一对齐：顶层键与 output_contract 完全一致，无缺键、无改名、无多余键（字段对齐/输出契约完整）。
- [ ] 正文逐字提取：不漏行、不丢段，页眉页脚与脚注未混入正文，margin 块单独记录（提得全）。
- [ ] 多栏按版面顺序输出：不串栏、不错行、相邻段落不拼成一句（排得对）。
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母可继续处理（拆得清）。
- [ ] 每段文字、每张表格可指回页码与区块，读不出的部分如实标注（核得回）。
- [ ] 每个 `reported` 字段都有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 字段四态齐全：reported / not_reported / source_conflict / extraction_failed，且无契约外字段（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations/degradations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`layout.py --help`、`verify.py --help`、`verify.py --selftest` 与一次正式 verify 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON 或坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体、页码错乱：分别标 `limitations`（`encrypted` / `scanned` / `image_table` / `garbled_font` / `page_number_mismatch`）并写 `pending_human`，不猜测补齐。
- 缺软件（如 ocr-tool 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 `partial`。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 调用示例（示意，非正式案例）

```bash
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
# Agent 用 pdf-text-tool 提取文本块，写 /app/work/blocks.jsonl（示意）
python3 -B scripts/layout.py --work /app/work --blocks /app/work/blocks.jsonl --output /app/output
python3 -B scripts/bootstrap.py --record --input /input --output /app/output --work /app/work --field '{"answer":"<示意值>","answer_locator":"p3.col1.b12","answer_quote":"<逐字原文>"}'
python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
```

详细的方法规则、locator 方案与字段状态机见 `references/method.md`；输出 schema 与降级矩阵见 `references/contract.md`。
