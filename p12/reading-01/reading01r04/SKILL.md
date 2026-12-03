---
name: sci-pdf-reading
description: 科研文献 PDF 解析与可复核阅读 Skill：多栏阅读顺序还原、章节/表格/公式/图表结构提取、逐字证据溯源（locator+quote），并显式记录 limitations 与 uncertainty（缺数据不编造）。当需要解析科研 PDF 并产出可回到原文页码与区块的结构化结果时使用。
version: 2.0.0
---

# sci-pdf-reading：科研文献 PDF 解析与可复核阅读

## 1. 角色与何时使用

本 Skill 把科研 PDF 解析为可复核的结构化结果，并把每一步的置信度与不确定性显式写进产物。适用于阅读题中的解析、翻译、问答、提取、核验与知识结构化：多栏阅读顺序还原、章节层级、表格行列与单元格归属、公式与特殊字符保真、图表题注位置、页眉页脚与脚注分离。

不适用：无需回到原文证据的泛化问答；要求理解公式或图表科学含义的推理（本课题只按结构元素识别）。

核心设计取舍：**证据优先、置信分级、缺数据显式降级**。每个关键结论必须带 locator + 逐字 quote + confidence；读不出的结构写进 limitations，绝不猜值补齐。字段状态五态齐全：`reported / not_reported / source_conflict / low_confidence / extraction_failed`。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json` 与 `/input/task.md`；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名。PDF 按魔数 `%PDF-` 识别，图片按 PNG（`\x89PNG`）/JPEG（`\xff\xd8\xff`）魔数识别；文本按扩展名与 UTF-8 可解码性识别。
- 工作目录 `/app/work`；最终产物写 `/app/output/`。脚本用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。
- case.json 可能缺 output_contract：缺省契约字段为 `answer`；所有未知键保留、不改名、不删除。
- 单文件 >2MB 跳过并记入 `limitations.skipped_files`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串（取不到给 null 并降级）；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- case.json `output_contract` 的**全部字段**（原样键名；未填给 `null`/`[]`；未知字段保留）；
- `sources`：数组，每项含 `locator`（如 `p3.col2.b12`）、`quote`（逐字原文）、`page`、`type`、`method`（`native_text|ocr|inferred`）、`confidence`（0–1）；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` / `extraction_failed` 四个数组；
- `pending_human`：需要人工接管的位置列表；
- `limitations`：结构化降级记录（见 §5）；
- `change_log`：数组，按时间记录每次落盘与改动；
- `runtime`：起止时间、阶段、真实消耗记录。

其余可编辑产物：`full_text.md`（阅读顺序正文）、`structure.json`（章节/表格/公式/图表/页眉页脚结构）、`report.md`（人类可读摘要）。result.json 为硬性必需。

**证据强度规则**：关键结论、数值、图元必须能指回逐字片段；冲突信息两项都记录并标 `source_conflict`；confidence < 0.8 记入 `uncertainty.low_confidence`；材料未报告的写 `not_reported`；结构无法提取的写 `extraction_failed`。字段语义与取值规范见 `references/evidence-contract.md`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架（partial），之后只做增量改进。任何中途异常都不允许留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 动作 |
|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | 扫描 /input，运行 `scripts/bootstrap.py` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 提取与版式 | 3–12 min | ≤24 | 用 pdf-text-tool 逐页提取文字层与 bbox，转 JSONL 块；`scripts/layout.py` 还原阅读顺序与结构 |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 按 output_contract 逐字段填值，回填 locator+quote+confidence，写 report.md |
| 3 定稿 | 14.5–15 min | — | `scripts/verify.py` 校验并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别 PDF 与材料，运行 bootstrap；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：pdf-text-tool 逐页提取文本与坐标块（bbox），转成 layout.py 的 JSONL 块格式（`page/x0/top/x1/bottom/text`），运行 `python3 -B scripts/layout.py --blocks blocks.jsonl --output /app/output` 还原阅读顺序、分离页眉页脚、识别章节/表格/公式/图表。扫描件或无语文字层用 pdf-render-tool + ocr-tool，块标 `method=ocr`。
- 阶段 2：逐字段填 output_contract；每条结论回填 locator+quote+confidence；未报告写 not_reported，冲突写 source_conflict，低置信写 low_confidence，读不出写 extraction_failed。每填一次更新 change_log。
- 阶段 3：`python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json`；退出码非 0 修复后重跑；再跑 `python3 -B scripts/verify.py --selftest`。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性，无随机成分）。

## 5. 降级与不确定性模型（本版重点）

**五层状态，缺什么写什么：**

1. `reported`：有 locator + quote + confidence ≥ 0.8，正常填值。
2. `not_reported`：材料确无此项 → 契约字段置 null 或 `"not_reported"`，写入 `uncertainty.not_reported`。
3. `source_conflict`：两个来源不一致 → 双方 locator+quote 都记录，不静默择一。
4. `low_confidence`：有值但证据弱（OCR 错字、推测结构）→ 填值并标低置信，写 reason。
5. `extraction_failed`：结构无法恢复 → 置 null，记入 `extraction_failed` 与 `limitations`，不猜。

`limitations` 结构化键（能测出哪种写哪种，测不出不写）：`encrypted` / `scanned` / `image_table` / `garbled_font` / `missing_software` / `skipped_files` / `truncated`。每项含 `detected`（bool）、受影响 `pages`/`items`、`handoff`（人工接管位置）。检测与处置对照见 `references/degradation-taxonomy.md`。

**诚实底线**：材料缺失、软件不可用、数值无法读出，一律写入 limitations + pending_human，绝不编造章节、数值或运行记录。

## 6. 自检清单（对照评分维度逐条勾选）

- [ ] result.json 存在且合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、limitations、change_log（调用与易用）。
- [ ] 正文逐字提取：不漏行、不丢段，页眉页脚与脚注未混入正文（提得全）。
- [ ] 多栏按版面顺序：不串栏、不错行、相邻段落不拼成一句（排得对）。
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母结构可继续处理（拆得清）。
- [ ] 每段文字、每张表格可指回页码与区块，读不出的部分如实标注（核得回）。
- [ ] 每个数值/结论都有 locator + 逐字 quote + confidence；冲突来源都记录（可核验）。
- [ ] 字段五态齐全：reported / not_reported / source_conflict / low_confidence / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件/缺数据写入 limitations + pending_human（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `scripts/bootstrap.py --help`、`scripts/layout.py --help`、`scripts/verify.py --selftest`、`scripts/verify.py`（正式校验）各跑一遍退出码 0（稳定性）。

## 7. 文件布局

- `scripts/bootstrap.py`：阶段 0 骨架与输入发现；`--input/--output/--work` 缺省 `/input`、`/app/output`、`/app/work`。
- `scripts/layout.py`：阅读顺序 + 结构 + 置信分级；输入 JSONL 块或嵌套块；输出 `full_text.md` + `structure.json`。
- `scripts/verify.py`：契约校验 + `--selftest` 自检（空输入/坏 JSON/好结果/坏结果场景）。
- `references/evidence-contract.md`：证据与不确定性字段规范；`references/degradation-taxonomy.md`：降级分类与人工接管表。
