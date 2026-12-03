---
name: repro-reading
description: 论文复现与方法验证的科研阅读 Skill：把固定科研材料解析为可复核的复现闭环（材料定位—环境配置—参数复原—代码运行—结果比较—差异归因—复现结论），关键结论逐字溯源（locator+quote），先落盘骨架再增量改进。适用于把论文材料映射为可执行参数表、环境快照、结果对比与归因报告的阅读/提取/核验任务。
version: 1.0.0
---

# repro-reading：论文复现与方法验证

## 1. 角色与何时使用

本 Skill 把一份科研材料（论文正文、附录、代码仓、数据、日志）解析为**可复核的复现闭环**，围绕四问交付：

- 找得齐：代码/数据/参数/依赖/许可是否定位到具体版本，缺失项显式登记；
- 跑得对：环境与关键参数是否按论文复原，而非照抄仓库默认值或本机习惯；
- 对得上：复现指标与论文关键指标是否可比，偏差是否落在事前声明的容差内；
- 讲得清：差异是否归因到环境/数据/实现/描述不足，结论能否被他人按记录独立复核。

适用于阅读题中的参数复原、环境快照、结果比较、差异归因与复现报告任务；不适用于无需回到原文证据的泛化问答。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json` 与 `/input/task.md`；科研材料（PDF/PNG/JPEG/文本）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，**不假设固定文件名或键名**；PDF 按魔数 `%PDF-`、图片按 PNG/JPEG 魔数识别（见 `scripts/evidence.py::sniff_kind`）。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键**不删除、不改名**，缺值给 `null`。
- 脚本用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约

- 必须产出 `/app/output/result.json`，顶层至少含：
  - `case_id`：字符串（优先取 case.json 的 `case_id`/`id`，缺则 `unknown`）；
  - `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - case.json `output_contract` 的**全部字段**（原样键名，缺值 `null`，未知字段保留）；
  - `sources`：数组，每项含 `locator`（页码/列/区块/段落，如 `p3.col2.b12.p4`）与 `quote`（逐字原文），可加 `page`/`type`/`note`；
  - `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
  - `pending_human`：数组（需人工接管处）；`errors`/`degradations`/`limitations`：数组；
  - `artifacts`：主产物路径映射（`report.md`、`full_text.md`、`params.md` 等）；
  - `change_log`：数组，按时间记录每次落盘与改动。
- 除 result.json 外可产出可编辑产物：`report.md`（复现报告）、`full_text.md`（按阅读顺序正文）、`params.md`（可执行参数表）、`env_snapshot.md`（环境快照）；`result.json` 为硬性必需。
- 关键结论、数值、图元必须能回到材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | `/input` 全部文件 | 运行 `scripts/bootstrap.py` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 材料定位 | 3–8 min | ≤16 | 骨架 + PDF | 正文抽取（pdf-text-tool 页/bbox）、`full_text.md`、复现清单（代码/数据/参数/依赖/许可+版本+缺失态） |
| 2 参数与环境 | 8–12 min | ≤20 | full_text + task.md | 对齐正文/附录/代码默认值，`params.md`（分论文给出/代码推断/自设三类）、`env_snapshot.md` |
| 3 运行与归因 | 12–14 min | ≤16 | params + 材料 | 可运行则运行，否则诚实降级；对齐论文指标/曲线/表并定容差，写差异归因 |
| 4 定稿 | 14–15 min | — | result.json | `scripts/selftest.py` 自检并修正，最后落盘 |

- 阶段 0：`bootstrap.py` 扫描并识别材料、读取 case.json/task.md、落盘骨架与 manifest；坏 JSON/缺材料自动降级，仍写合法骨架。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页取文本与坐标块，还原阅读顺序；扫描件/无语文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：每个关键参数记录取值依据（论文明确给出 / 从代码推断 / 自设）与 locator+quote；正文、附录、代码默认值冲突时逐条登记 `source_conflict`。
- 阶段 3：记录实际运行命令、commit、环境快照、日志；不伪造运行记录；结果与论文表/图对齐时写明口径、容差与统计方式，区分数值波动与方法性差异。
- 阶段 4：`python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json`，退出码非 0 时修复后重跑；每次落盘前 `change_log` 追加记录；重复运行结果一致（确定性，无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 合法 JSON，含 case_id、status、全部 output_contract 字段、sources、uncertainty、change_log（调用与易用）。
- [ ] 正文逐字抽取：不漏行不丢段，页眉页脚与脚注未混入正文（提得全）。
- [ ] 章节/表格/公式/图表按版面顺序还原，不串栏不错行（拆得清）。
- [ ] 每段文字、每张表格可指回页码与区块，读不出的部分如实标注（核得回）。
- [ ] 每个数值/结论都有 locator + 逐字 quote；冲突来源都记录并标 `source_conflict`（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 复现闭环七环节（材料定位—环境配置—参数复原—代码运行—结果比较—差异归因—复现结论）均有对应产物或显式 `not_reported`。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`evidence.py --help`、`selftest.py --help` 与 selftest 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

- 缺材料：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造参数与数值。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记 `limitations.oversize`。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 代码仓不可访问、依赖冲突、算力不足、数据需申请、评价脚本缺失、结果对不上：分别写 `pending_human` 或 `limitations`，可运行部分仍给出 partial 结果。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃；骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 脚本与资源（相对路径，仅标准库）

| 文件 | 作用 |
|---|---|
| `scripts/bootstrap.py` | 输入发现 + 落盘第一版 result.json 骨架与 `/app/work/manifest.json` |
| `scripts/evidence.py` | locator/quote 构造、冲突保留、鲁棒 I/O、魔数识别、状态判定 |
| `scripts/selftest.py` | 校验 result.json 契约，退出码 0/1 |
| `references/checklist.md` | 七环节最小产物、参数分类、四态、异常降级对照表 |

三个脚本均支持 `--help` 且只依赖标准库；调用一律用相对路径，例如
`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。
