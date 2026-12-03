---
name: sci-pdf-ir-parser
description: 科研文献 PDF 解析与可复核阅读 Skill。以版本化规范中间表示（canonical IR）为中心，把 PDF 解析为可回到原文页码/区块的结构化结果：多栏阅读顺序还原、章节/表格/公式/图表结构提取、页眉页脚与脚注分离、逐字证据溯源（locator+quote）与诚实降级。当需要解析科研 PDF 并产出可复核、可编辑、可继续处理的结构化结果时使用。
version: 1.1.0
---

# sci-pdf-ir-parser：科研文献 PDF 解析（IR 为中心）

## 1. 角色与何时使用

本 Skill 把一份科研 PDF 解析为**可复核、可编辑、可继续处理**的结构化结果：多栏阅读顺序还原、章节层级、表格行列与单元格归属、公式与特殊字符保真、图表与题注位置、页眉页脚与脚注分离、参考文献定位。适用于阅读题中的解析、翻译、问答、提取、核验与知识结构化任务。

**不适用**：无需回到原文证据的泛化问答；需要理解公式或图表科学含义的推理（本题只按结构元素识别，不要求理解含义）。

**本版核心设计取舍（与常见的 phase 式脚本不同）**：以单一版本化规范中间表示 `document.json`（canonical IR）为中心；`provenance-first`（每个提取单元从诞生起携带 locator+quote+kind+confidence）；**校验顺序内插**（extract/layout/assemble 每个阶段结束后立即校验本阶段输出，而非最后统一 verify）。这使得“核得回”由装配层强制保证，而不是事后检查。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`（本次案例任务说明）；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- **先扫描 `/input` 发现文件，不假设固定文件名或键名**；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别（见 `scripts/core_impl.py::discover_inputs`）。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：此时缺省契约字段为 `answer`；所有未知键不删除、不改名、保留原键名与顺序。
- 脚本一律用相对路径调用：`python3 -B scripts/main.py --input /input --output /app/output --work /app/work`。
- 单文件 >2MB 跳过并记入 `skipped`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串（无则 `null`）；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- case.json `output_contract` 的**全部字段**（原样键名回填到顶层，缺值给 `null`/`[]`，未知字段保留）；
- `sources`：数组，每项含 `locator`（如 `p3.b12`）、`quote`（逐字原文）、`field`、`page`/`type` 可选、`quote_verified`（逐字回查结果）；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：数组，列出需人工接管的位置与原因；
- `change_log`：数组，按时间记录每次落盘与改动（时间只写日志，不参与排序，保证确定性）；
- `errors` / `degradations` / `limitations` / `runtime`：运行状态与限制。

除 `result.json` 外产出可编辑产物：`full_text.md`（按阅读顺序的正文，页眉页脚单列附录）、`structure.json`（章节/表格/公式/图表结构）、`report.md`/`report.json`（人类可读自检摘要）。`result.json` 为硬性必需。

**证据铁律**：每个关键结论、数值、图元必须能回到材料中的逐字片段；`scripts/core_impl.py::assemble_fields` 会把每条 `quote` 与提取文本做逐字回查，命中标记 `quote_verified=true`，未命中自动降为 `low_confidence` 并写 `note`，**不允许无依据自由文本**。冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 架构与中间表示（差异化设计）

```text
/input ──发现──> case.json/task.md/PDF ──Harness 工具──> work/blocks.jsonl
                                                                 │
        work/manifest.json（运行状态）                             │
        work/document.json（canonical IR，schema_version 版本化）  │
        work/fields.json（模型填写的契约值 + evidence）            │
                                                                 ▼
        output/result.json + full_text.md + structure.json + report.md
```

- **`document.json`（IR）**：`schema_version` + `ordered_blocks`（每块 locator/quote/kind/confidence）+ `structure`（章节树/图注/表注/公式/脚注/参考文献/页眉页脚）+ `page_meta` + `full_text`。
- **`fields.json`**：模型负责理解与作答，把 `{字段:值}` 与 `{字段:[{locator,quote,page,type}]}` 写入此文件；`assemble` 阶段装配进 result 并逐字回查。脚本不替模型“编答案”，只强制契约与证据完整。
- **模块拆分**：`main.py`（薄编排 + 骨架落盘 + 降级）、`core_impl.py`（IR 构造/版面算法/结构识别/装配校验）、`selftest.py`（自检套件）。

## 5. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进，任何中途异常都不许留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 | 脚本命令 |
|---|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `main.py bootstrap` 写 result.json 骨架 + work/manifest.json | `python3 -B scripts/main.py --stage bootstrap ...` |
| 1 提取与版式 | 3–12 min | ≤24 | PDF + 骨架 | Harness pdf-text-tool 逐页取块 → work/blocks.jsonl；`main.py layout` 还原阅读顺序 → document.json + full_text.md + structure.json | `python3 -B scripts/main.py --stage layout ...` |
| 2 填字段与证据 | 12–14.5 min | ≤34 | IR + task.md | 逐字段填 work/fields.json（值 + locator/quote）；`main.py assemble` 装配并逐字回查 | `python3 -B scripts/main.py --stage assemble ...` |
| 3 定稿 | 14.5–15 min | — | result.json | `main.py verify` 自检，退出码非 0 时修复后重跑 | `python3 -B scripts/main.py --stage verify ...` |

- **阶段 0**：读 case.json 与 task.md，识别 PDF 与材料，运行 `bootstrap`；case.json 缺失/坏 JSON 时自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架。
- **阶段 1**：用 Harness 的 pdf-text-tool 逐页提取文本与坐标块（bbox），写成 `work/blocks.jsonl`（`page/x0/top/x1/bottom/text` 每行一 JSON）；运行 `layout` 还原阅读顺序、按“纯页码 + 跨页重复”分离页眉页脚。扫描件或无语文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。**块提取本身由 Harness 工具完成，脚本只负责确定性版面算法。**
- **阶段 2**：模型按 output_contract 逐字段在 `work/fields.json` 填值，每条结论回填 locator+quote；运行 `assemble` 装配与逐字回查。未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- **阶段 3**：`python3 -B scripts/main.py --stage verify ...`；退出码 0 表示结构合法（含空输入/坏 JSON 的合法降级），软问题见 `report.md` 后修正重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（无随机数，时间只写日志）。

## 6. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 正文逐字提取：不漏行、不丢段，页眉页脚与脚注未混入正文（提得全）。
- [ ] 多栏按版面顺序输出：不串栏、不错行、相邻段落不拼成一句（排得对）。
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母结构可继续处理（拆得清）。
- [ ] 每段文字、每张表格可指回页码与区块，读不出的部分如实标注（核得回）。
- [ ] 每条 `sources` 都有 locator + 逐字 quote 且 `quote_verified` 已回查；冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / low_confidence（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果且退出码 0（异常处理）。
- [ ] 交付前 `main.py --help` 与 `selftest.py` 各跑一遍，`selftest.py` 全部 PASS（运行稳定性）。

## 7. 降级策略

- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；`case_json_bad` 置 `input_error`，`case_json_missing` 且有材料时置 `partial`。单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（如 `encrypted`、`scanned`、`image_table`、`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃（见 `main.py::main` 的 finally 防线）。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 8. 运行与验证

```bash
python3 -B scripts/main.py --help
python3 -B scripts/selftest.py
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
```

三个脚本只用 Python 标准库，无第三方依赖；路径一律相对调用。
