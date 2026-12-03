---
name: sci-pdf-reading
description: >-
  科研文献 PDF 结构解析与可复核阅读 Skill：多栏阅读顺序还原、章节/表格/公式/图表结构提取、
  逐字证据溯源（locator+quote）与诚实降级；内置 900 秒/64 请求阶段预算、3 分钟内早落盘骨架协议
  与 selftest 自检脚本。当需要把科研 PDF 解析为可回到原文页码与区块的结构化结果时使用。
version: 1.1.0
---

# sci-pdf-reading：科研文献 PDF 结构解析（阶段预算版）

## 1. 角色与何时使用

本 Skill 把一份科研 PDF 解析成可复核的结构化结果：多栏阅读顺序还原、章节层级、表格行列与单元格归属、
公式与特殊字符保真、图表与题注位置、页眉页脚与脚注分离，并为每个关键结论保存 `locator + quote` 逐字证据。

适用：阅读题中的解析、翻译、问答、提取、核验与知识结构化任务，只要结论需要回到原文页码与区块。
不适用：无需回到原文证据的泛化问答；需要理解公式或图表科学含义的推理（本题按结构元素识别，不要求理解含义）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`（本案例任务说明）；
  科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- **先发现、后假设**：扫描 `/input` 全量文件，不假设固定文件名或键名。PDF 按魔数 `%PDF-` 识别，
  图片按 PNG（`\x89PNG`）/JPEG（`\xff\xd8\xff`）魔数识别，纯文本按可解码性识别。
- `case.json` 可能缺 `output_contract`：此时缺省契约字段为 `answer`；未知键不删除、不改名、不重排。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`；`result.json` 为硬性必需。
- 脚本一律相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约

`/app/output/result.json` 顶层至少包含：

| 键 | 要求 |
|---|---|
| `case_id` | 字符串，取 `case.json.case_id`，缺失时用文件名兜底 |
| `status` | `ok \| partial \| insufficient_evidence \| input_error` 之一，诚实标注 |
| 契约字段 | `output_contract` 的**全部字段原样回填**：已证实给值，未证实给 `null`/`[]` |
| `sources` | 数组，每项含 `locator`（如 `p3.col2.b12`）与 `quote`（逐字原文），可加 `page`/`type` |
| `uncertainty` | 对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组 |
| `pending_human` | 数组，列出需人工接管的位置与原因 |
| `change_log` | 数组，按时间记录每次落盘与改动（含阶段与理由） |
| `errors` / `degradations` | 数组，记录异常与降级，不静默 |
| `runtime` | 对象，记录阶段时间戳与请求估算，不伪造 |

另产出可编辑产物：`report.md`（人类可读摘要）、`full_text.md`（按阅读顺序正文）、`structure.json`（章节/表格/公式/图表）。
每条契约字段在 `sources` 中有对应证据；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次请求 / 每响应 16384 token）

**强制：前 3 分钟内必须落盘一版 result.json 骨架（cp0），之后每个阶段只做增量改进，不回退已证实字段。**

| 阶段 | 时间窗 | 请求预算（累计） | 输入 | 输出 | 检查点 |
|---|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全量 | `bootstrap.py` 写 result.json 骨架 + `manifest.json` | cp0 |
| 1 提取与版式 | 3–12 min | ≤26 | PDF + 骨架 | pdf-text-tool → JSONL 块 → `layout.py` 阅读顺序 → `full_text.md`、`structure.json` 初稿 | cp1 |
| 2 填字段与证据 | 12–14.5 min | ≤40 | 初稿 + task.md | 逐字段填契约值、evidence map、`report.md` | cp2 |
| 3 定稿 | 14.5–15 min | ≤48 | result.json | `selftest.py --verify` 自检并修正，最后落盘 | cp3 |

- 预算预留 16 次请求给异常重试与降级，硬上限 64；每响应含推理 ≤16384 token，估算时留出推理余量。
- **检查点协议（本版核心）**：cp0 在 3 分钟内必须完成，即使契约字段全空，也要有 `case_id/status/sources/uncertainty/change_log` 的合法骨架；
  cp1–cp3 每阶段结束必须重写 result.json 并追加 `change_log`。任何中途异常都只做增量标注，绝不留空产物。
- **增量规则**：已填且带 `locator+quote` 的字段，后续阶段只可补充证据或经 `change_log` 显式修正，不得静默覆盖；
  未证实字段保持 `null`/`[]`，绝不回退为编造值。
- **确定性**：`layout.py` 为纯几何确定性算法，无随机成分；重复运行同一输入产出相同结构（壁钟时间戳除外）。
- 阶段 0：读 case.json 与 task.md，识别 PDF 与材料，运行 `bootstrap.py`；case.json 缺失或坏 JSON 时脚本自动降级为
  `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页提取文本与坐标块（bbox），转成 `layout.py` 的 JSONL 块格式
  （`page/x0/top/x1/bottom/text`，可带 `font/size`），运行 `layout.py` 还原阅读顺序、分离页眉页脚；
  扫描件或无语文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：按 output_contract 逐字段填值，每条结论回填 locator+quote；未报告写 `not_reported`，
  冲突写 `source_conflict`，低置信写 `low_confidence`。
- 阶段 3：`python3 -B scripts/selftest.py --verify --case /input/case.json --result /app/output/result.json`；
  退出码非 0 时修复后重跑。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、change_log（调用与易用）。
- [ ] 正文逐字提取：不漏行、不丢段，页眉页脚与脚注未混入正文（提得全）。
- [ ] 多栏按版面顺序输出：不串栏、不错行、相邻段落不拼成一句（排得对）。
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母结构可继续处理（拆得清）。
- [ ] 每段文字、每张表格可指回页码与区块，读不出的部分如实标注（核得回）。
- [ ] 每个数值或结论都有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/selftest.py --selftest` 与 `--verify` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

| 场景 | 处置 |
|---|---|
| 缺 PDF 或材料不足 | `status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值 |
| 坏 JSON / 坏编码 | 捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录 |
| 加密 PDF / 无文字层扫描件 / 图片型表格 / 乱码字体 | 分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜补 |
| 缺软件（如 OCR 不可用） | 标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial |
| 写盘失败 | 降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃 |
| 任何中途异常 | 不留空产物：骨架已在 cp0 落盘，异常只做增量标注 |

## 7. 脚本与调用

```bash
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work   # cp0
python3 -B scripts/layout.py   --blocks /app/work/blocks.jsonl --output /app/output --work /app/work   # cp1
python3 -B scripts/selftest.py --verify --case /input/case.json --result /app/output/result.json        # cp3
python3 -B scripts/selftest.py --selftest                                                                  # 交付自检
```

三个脚本只依赖 Python 标准库，路径全部相对，可直接在 `/app` 下运行；详情见 `references/quality-checklist.md`
与 `references/block-schema.md`。
