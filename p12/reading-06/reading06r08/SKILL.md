---
name: repro-param-verify
description: 论文复现与差异归因 Skill：把材料定位、环境配置、参数复原、代码运行、结果比较、差异归因、复现结论七环节固化为可复核流程，运行包内候选数值方法并与论文指标按事前容差比对，输出带 locator+quote 证据的 result.json。当需要复现论文、验算参数/代码/指标并归因差异时使用。
version: 1.1.0
---

# repro-param-verify：论文复现·参数/代码/指标验算与差异归因

## 1. 角色与何时使用

本 Skill 针对「参数/代码/指标验算与差异归因」子场景：给定论文材料（PDF 优先）与包内候选实现，走完复现闭环，核对原始来源、实际环境与事前容差，交付可复核结果。
适用：论文复现、指标验算、参数对齐、运行结果与论文表/曲线比对、差异归因、复现报告。
不适用：与原文证据无关的泛化问答；不要求回到原文证据的纯翻译/摘要；不以真实材料为依据的编造性写作。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`；论文与候选代码也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名：PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别，代码/JSON/Markdown 按扩展名识别。
- 工作目录 `/app/work`（临时），最终产物写 `/app/output/`。
- case.json 可能缺 output_contract：此时缺省契约字段为 `answer`；所有未知键不删除、不改名、不忽略。
- 脚本一律用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串，来自 case.json；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- `artifacts`：对象，含 `main`（主产物路径）与 report/params/comparison/attribution 等可编辑产物；
- case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
- `sources`：数组，每项含 `locator`（页码/区块/段落，如 `p3.col2.b12`）与 `quote`（逐字原文），可加 `page`/`type`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：数组，列出需人工接管的位置与原因；
- `change_log`：数组，按时间顺序记录每次落盘与改动；
- `errors` / `degradations` / `limitations`：异常、降级与边界说明。

除 result.json 外可产出 `report.md`（复现报告）、`params.json`（参数复原表）、`comparison.json`（结果对比表）、`attribution.json`（归因条目）；`result.json` 为硬性必需。
关键结论、数值、图元必须能回到材料逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先运行 bootstrap.py 落盘一版 result.json 骨架，之后只做增量改进，绝不推倒重写。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `scripts/bootstrap.py` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 材料定位与证据 | 3–8 min | ≤18 | PDF + 骨架 | 论文声明清单、证据 map、`full_text.md` 初稿 |
| 2 环境与参数复原 | 8–11 min | ≤18 | 论文 + 代码 | 环境快照、`params.json`、参数依据三类划分 |
| 3 代码运行与结果比较 | 11–14 min | ≤18 | 候选实现 | 运行日志、`comparison.json`、容差判定 |
| 4 归因与定稿 | 14–15 min | ≤4 | comparison + task.md | `attribution.json`、`report.md`、verify.py 自检后落盘 |

- 阶段 0：读 case.json 与 task.md，识别 PDF 与候选代码，运行 bootstrap.py；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页提取文本与坐标块（bbox），转成 JSONL 块格式（`page/x0/top/x1/bottom/text`）还原阅读顺序，分离页眉页脚；扫描件或无语文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。定位论文声明的代码/数据/参数/依赖/许可证，缺失项显式登记，不默默跳过。
- 阶段 2：记录依赖版本、硬件/驱动、随机种子与关键系统设置，输出可重建的环境快照；每个关键参数区分「论文明确给出 / 从代码推断 / 自行设定」三类，正文、附录与代码默认值冲突时三者并列记录并标 `source_conflict`。
- 阶段 3：运行包内两份候选数值方法（先读代码确认入口与依赖，缺依赖/算力不足标 `missing_software` 并降级）；把复现输出与论文表格/曲线/指标对齐，用 `scripts/verify.py compare --ref --got --tol --mode` 做容差判定，区分数值波动与方法性差异。
- 阶段 4：差异归因到环境/数据/实现/论文描述不足/数值波动之一（见 references/protocol.md），写出分级结论（可复现/部分复现/不可复现），`scripts/verify.py validate` 自检修正后最后落盘。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性布局，无随机成分）。

## 5. 七环节闭环（对应「找得齐、跑得对、对得上、讲得清」）

1. **材料定位**：定位论文声明的代码、数据、参数、依赖、许可证与版本；缺失项写入 `uncertainty.not_reported`，不默认补值。
2. **环境配置**：记录依赖版本、硬件/驱动、随机种子、系统设置，识别与论文声明不一致处。
3. **参数复原**：每个关键参数给取值依据（三类划分），正文/附录/代码冲突时并列记录。
4. **代码运行**：按论文复原入口与参数，而非仓库默认值；记录命令、日志、退出码。
5. **结果比较**：明确口径、容差与统计方式；用 verify.py compare 判定，数值波动≠方法性差异。
6. **差异归因**：归因到 env/data/impl/paper_underreported/numeric_noise/unexplained 之一，未归因写 pending_human。
7. **复现结论**：给可复现/部分复现/不可复现分级结论及依据，附证据链接可独立复核。

## 6. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、artifacts.main、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用性）。
- [ ] 七环节闭环完整：材料定位→环境→参数→运行→比较→归因→结论，无断点（任务完成度 15 分）。
- [ ] 复现指标、曲线与表格数值与论文一致且在容差内；不一致处有归因，不静默改数（结果正确性 15 分）。
- [ ] 论文声明的主要材料、关键超参、数据切分、复现结论所需证据全部覆盖（结果完整性 5 分）。
- [ ] 每个关键结论都有 locator + 逐字 quote；冲突来源都记录，他人可按 commit/环境快照/命令重跑（结果可核验性 5 分 + 增益可验证性）。
- [ ] 加载本 Skill 比基础 Agent 产出更完整：参数表、对比表、归因表均为结构化可复用产物（质量增益 15 分）。
- [ ] 减少环境试错、参数查找、重复运行与人工核对条目数（效率增益 5 分）。
- [ ] 生成带证据链接的复现报告，而非零散结论（新增能力/方法改进/创新证据）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件/缺数据写入 limitations，不伪造运行记录（诚实性 + 异常处理）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理 3 分）。
- [ ] 交付前 `scripts/selftest.py` 与 `scripts/verify.py validate` 各跑一遍退出码 0（运行稳定性 4 分）。

## 7. 降级策略

- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON 或坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（如 `encrypted`、`scanned`、`image_table`、`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR、依赖包、算力不足）：标 `missing_software`/`insufficient_compute`，用可用部分诚实降级为 partial，不伪造运行结果。
- 结果对不上：判定口径与容差，先查数值波动再查方法性差异，逐条归因，无法归因写 pending_human。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 8. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
python3 -B scripts/verify.py --case /input/case.json --result /app/output/result.json
python3 -B scripts/verify.py compare --ref 0.835 --got 0.831 --tol 0.01 --mode abs
python3 -B scripts/selftest.py
```

交付前逐一运行 `--help`、`selftest.py` 与 `verify.py validate`，确认退出码均为 0。
