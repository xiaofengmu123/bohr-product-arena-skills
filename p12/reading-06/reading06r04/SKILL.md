---
name: sci-repro-verify
description: 论文复现与方法验证 Skill：材料定位、参数/代码/指标验算、结果比较与差异归因，逐字证据溯源（locator+quote）与诚实降级（limitations/uncertainty 显式化）。读取科研论文并完成解析、提取、核验、复现验算与归因，产出可复核结构化结果时使用。
version: 1.0.0
---

# sci-repro-verify：论文复现与方法验证

## 1. 角色与何时使用
本 Skill 把一份科研材料（PDF/图片/文本/代码/数据）解析为可复核的结构化结果，并按题目完成解析、翻译、问答、提取、核验、复现验算或知识结构化。核心目标是四个闭环：**找得齐**（代码/数据/参数/依赖/许可证定位到版本，缺失显式登记）、**跑得对**（环境与参数按论文复原而非仓库默认）、**对得上**（复现指标与论文可比、偏差落入事先容差）、**讲得清**（差异归因到环境/数据/实现/描述不足，可独立复核）。
不适用：无需回到原文证据的泛化问答；需要理解公式/图表科学含义的推理（本 Skill 只识别与对齐结构元素和数值，不做语义推断）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG/GIF 魔数识别，文本按内容判定（不依据扩展名或错误领域标签）。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本一律相对路径调用，如 `python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约（result.json 硬性必需）
必须产出 `/app/output/result.json`，顶层至少包含：

| 字段 | 要求 |
|---|---|
| `case_id` | 字符串，从 case.json 取，缺失时降级为文件名/`unknown` |
| `status` | `ok` / `partial` / `insufficient_evidence` / `input_error` 之一，诚实标注 |
| output_contract 全部字段 | 原样键名回填；缺值给 `null`/`[]`；未知字段保留，不改名不删除 |
| `artifacts` | 主产物路径：`result_json`（必填）、`report_md`/`full_text_md`/`structure_json`（有则填） |
| `sources` | 数组，每项含 `locator`（页码/区块/段落）+ `quote`（逐字原文），可加 `page`/`type` |
| `evidence_map` | `{契约字段 → [locator...]}`，把每个结论字段指回来源 |
| `uncertainty` | `{not_reported, conflicts, low_confidence}` 三个数组 |
| `pending_human` | 需人工接管项（材料缺口、权限、算力、评价脚本缺失等） |
| `limitations` / `errors` / `degradations` | 降级与异常记录，显式化 |
| `change_log` | 数组，按时间记录每次落盘与改动 |
| `runtime` | `{schema_version, started_at, ended_at}` |

复现类案例追加 `reproduction` 对象（非复现题为 `null` 或省略）：`materials`（材料清单+版本+来源）、`parameters`（参数复原：论文值/代码默认/调和值/依据）、`environment`（依赖/硬件/随机种子快照）、`comparison`（论文值 vs 复现值 vs 容差 vs 判定）、`attribution`（差异归因+证据+置信度）、`conclusion`（reproducible/partially_reproducible/not_reproducible/insufficient_evidence）。
除 result.json 外可产出 `report.md`（人类可读摘要）、`full_text.md`（阅读顺序正文）、`structure.json`（章节/表格/公式/图表结构）。**关键结论、数值、图元必须能回到材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。**

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进；任何中途异常都不得留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | 运行 `python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`，写 result.json 骨架 + `/app/work/manifest.json` |
| 1 提取与版式 | 3–11 min | ≤26 | PDF/材料 + 骨架 | 用 Harness `pdf-text-tool` 逐页取文本与 bbox；多栏时先 `sortblocks` 排序；写 `full_text.md`、`structure.json` 初稿 |
| 2 填字段与证据 | 11–14 min | ≤30 | 初稿 + task.md + output_contract | 逐字段回填、`evidence_map`、复现验算（如题要求运行包内候选方法）、`report.md` |
| 3 定稿 | 14–15 min | 剩余 | result.json | `python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json`，非 0 修复后重跑，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别材料，运行 bootstrap；坏 JSON/缺 case.json 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。**每次落盘前更新 `change_log`。**
- 阶段 1：`pdf-text-tool` 输出的 JSONL 块（`page/x0/top/x1/bottom/text`）可经 `python3 -B scripts/bootstrap.py sortblocks --blocks <f> --output <f>` 得到确定性多栏阅读顺序；扫描件/无语文字层用 `pdf-render-tool` + `ocr-tool`，结果标 `source=ocr` 并记入 limitations。
- 阶段 2：按 output_contract 逐字段填值；每条结论回填 locator+quote；四态标注见第 7 节。若题目要求运行代码：**先记录环境、依赖版本、关键参数、随机种子与原始命令/日志，再解释结果**，绝不按本机习惯或仓库默认随手设参；论文值与代码默认冲突时两者都记录并注明取值依据。复现指标对比必须写明口径、容差与统计方式，区分数值波动与方法性差异。
- 阶段 3：verify 退出码非 0 时修复后重跑；重复运行结果一致（确定性布局，无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、artifacts、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 正文逐字提取：不漏行、不丢段，页眉页脚与脚注未混入正文（提得全）。
- [ ] 多栏按版面顺序输出：不串栏、不错行、相邻段落不拼成一句（排得对）。
- [ ] 章节层级、表格行列与单元格归属、公式上下标与希腊字母结构可继续处理（拆得清）。
- [ ] 每段文字、每张表格可指回页码与区块，读不出的部分如实标注（核得回）。
- [ ] 每个数值/结论都有 locator + 逐字 quote；冲突来源都记录 `source_conflict`（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 复现题：材料/参数/环境/命令/日志/对比/归因七环节齐备，缺项显式登记（找得齐、跑得对、对得上、讲得清）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺 case.json 三种情况各降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/selftest.py` 全绿；`bootstrap.py --help`、`verify.py --help` 与 verify 各退出码 0（运行稳定性）。

## 6. 降级策略（缺数据/缺软件如实标注，不编造）
- 缺材料或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，`pending_human` 给出可人工接管位置，不编造章节、数值、参数或结论。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`），不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用可用部分（pdf-text-tool 已提取部分），诚实降级为 `partial`。
- 复现场景：仓库不可访问、依赖冲突、算力不足、数据需申请、评价脚本缺失、结果对不上，分别记入 `pending_human` 或 `attribution`，不把"未运行"写成"已运行"。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations + errors），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 证据与不确定性规则
- locator 格式：正文 `p{page}.col{col}.b{block}`；表格 `p{page}.t{row}.{col}`；图 `p{page}.f{n}`；公式 `p{page}.eq{n}`；代码/日志 `{file}:{line}`。
- quote 必须是材料中逐字原文（含大小写与符号），不得改写；转述结论单独写值，证据用原文支撑。
- 字段四态：`reported`（有 locator+quote）、`not_reported`（材料确实未给）、`source_conflict`（多来源不一致，全部记录）、`extraction_failed`（存在但读不出，标 limitation）。缺失内容绝不编造；无法判断不写成事实。
- 每次落盘前更新 `change_log`；复现运行只记录真实执行的环境、命令、原始输出与偏差，禁止伪造基准分数或运行结果。
