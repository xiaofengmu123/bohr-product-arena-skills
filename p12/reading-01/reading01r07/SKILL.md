---
name: sci-pdf-robust-reader
description: 科研文献 PDF 结构化解析与可复核阅读 Skill，鲁棒性优先：多栏阅读顺序还原、章节/表格/公式/图表结构提取、逐字证据溯源（locator+quote）与诚实降级；空输入、坏 JSON、缺参数、超大文件均优雅降级不崩溃。当需要解析科研 PDF 并产出可回到原文页码与区块的结构化结果时使用。
version: 2.0.0
---

# sci-pdf-robust-reader：科研文献 PDF 结构化解析（鲁棒性优先）

## 1. 角色与何时使用
把一份科研 PDF 解析为可复核的结构化结果，围绕四个质量目标：**提得全**（正文、图表题注、脚注、参考文献逐字提取，页眉页脚分离，不漏行不丢段）、**排得对**（双栏/多栏/跨页按版面顺序还原，不串栏、不错行、不把相邻段落拼成一句）、**拆得清**（章节层级、表格行列与单元格归属、公式上下标与希腊字母还原为可继续处理的结构）、**核得回**（每段文字/表格/公式/图表可指回原文页码与区块）。

适用于阅读题中的解析、翻译、问答、提取、核验与知识结构化。不适用：无需证据的泛化问答；需理解公式/图表科学含义的推理（本题按结构元素识别，不要求理解含义）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`（本次案例任务说明）；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名：PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别，文本按扩展名/UTF-8 探测识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- case.json 可能缺失或缺少 output_contract：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本一律相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。
- 只依据真实文件内容，不依据错误领域标签补造数据；不预写答案、不伪造运行记录。

## 3. 输出契约
- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`：字符串（降级案例可为空串）；
  - `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
  - `sources`：数组，每项含 `locator`（页码/区块/段落，如 `p3.col2.b12`）与 `quote`（逐字原文），可加 `page`/`type`/`field`；
  - `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
  - `pending_human`：需人工接管的清单；`change_log`：按时间记录每次落盘与改动；
  - `artifacts`：主产物路径列表；`evidence_map`：字段→证据映射；`errors`/`degradations`/`limitations`/`runtime`：如实记录异常、降级、限制与耗时。
- 除 result.json 外可产出 `report.md`（人类可读摘要）、`full_text.md`（按阅读顺序的正文）、`structure.json`（章节/表格/公式/图表结构）等可编辑产物；`result.json` 为硬性必需。
- 关键结论、数值、图元必须能回到材料逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架（partial），之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `scripts/bootstrap.py` 写 `/app/output/result.json` 骨架 + `/app/work/manifest.json` |
| 1 提取与版式 | 3–12 min | ≤24 | PDF + 骨架 | 逐页提取文本与坐标块，转成 JSONL 块格式，`scripts/layout.py` 还原阅读顺序，产出 `full_text.md`、`structure.json` 初稿 |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 output_contract、回填 locator+quote、产出 `report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | `scripts/verify.py` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别 PDF 与材料，运行 bootstrap.py；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架，退出码 0。
- 阶段 1：用 pdf-text-tool 逐页提取文本与坐标块（bbox），转成 JSONL 块格式（每行 `{"page":int,"x0":float,"top":float,"x1":float,"bottom":float,"text":str}`），运行 `python3 -B scripts/layout.py --blocks /app/work/blocks.jsonl --out /app/work/structure.json` 还原阅读顺序、分离页眉页脚；扫描件或无语文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：按 output_contract 逐字段填值，每条结论回填 locator+quote；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- 阶段 3：`python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性布局，无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 正文逐字提取：不漏行、不丢段，页眉页脚与脚注未混入正文（提得全）。
- [ ] 多栏按版面顺序输出：不串栏、不错行、相邻段落不拼成一句（排得对）。
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母结构可继续处理（拆得清）。
- [ ] 每段文字、每张表格可指回页码与区块，读不出的部分如实标注（核得回）。
- [ ] 每个数值或结论都有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果且退出码 0（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`layout.py --help`、`verify.py --help`、`selftest.py` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略
- 空输入目录：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，退出码 0。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料，退出码 0。
- 缺 case.json：按缺省契约 `answer` 处理，`status=insufficient_evidence`，`limitations` 记 `missing_case_json`。
- 超大文件：文本材料 >2MB 只登记不读内容，记 `oversized_text_material`；超大 PDF 记 `very_large_pdf`，不整体读入内存、不阻塞流程。
- 缺软件（pdf-text-tool/ocr-tool 不可用）：标 `missing_software`，用可用部分降级为 partial，不伪造运行记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_table`、`garbled_font`）与人工接管位置，不猜测补齐。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 交付前验证
```bash
python3 -B scripts/bootstrap.py --help && \
python3 -B scripts/layout.py --help && \
python3 -B scripts/verify.py --help && \
python3 -B scripts/selftest.py
```
四项退出码均为 0 才交付；selftest.py 覆盖空输入、坏 JSON、缺文件、超大文件、正常契约、布局还原、契约校验七类场景。
