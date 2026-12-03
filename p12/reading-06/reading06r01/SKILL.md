---
name: sci-repro-verify
description: 论文复现与方法验证 Skill：参数/代码/指标验算与差异归因。扫描材料、复原参数、运行候选数值方法、按事前容差对比指标、逐条差异归因，并为每个结论保留 locator + 逐字 quote 的 evidence_map。当需要围绕科研论文完成"找得齐、跑得对、对得上、讲得清"的复现闭环并交付可复核结果时使用。
version: 1.0.0
---

# sci-repro-verify：论文复现与方法验证

## 1. 角色与何时使用
本 Skill 把一个科研案例做成可复核的复现记录：材料定位、环境配置、参数复原、代码/数值方法运行、结果比较、差异归因、复现结论七步闭环。核心子场景为**参数/代码/指标验算与差异归因**——实际运行包内两份候选数值方法，核对原始来源、实际环境和事前容差，缺失的原始数据/仓库显式登记而非静默跳过。
- 适用：论文复现、方法验证、超参对齐、训练日志与论文表格对齐、指标核对、差异归因、生成带证据链接的复现报告。
- 不适用：无需回到原文证据的泛化问答；组织方合成试验不得冒充原作者代码、物理实验或全量 PMLB 复现。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 `case_id`、`output_contract`、任务约束）与 `/input/task.md`（本次案例说明）；材料（PDF、图片、文本、代码包、日志）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名：PDF 按魔数 `%PDF-` 识别，PNG/JPEG 按各自魔数识别，其余按扩展名与可读文本探测。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：此时缺省契约字段为 `answer`；所有未知键原样保留、不改名。
- 脚本一律用相对路径调用（Skill 根为工作目录）：
  `python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`

## 3. 输出契约
- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`：字符串；
  - `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
  - `primary_artifacts`：主产物文件名数组（如 `report.md`、`parameters.md`、`comparison.md`）；
  - `sources`：数组，每项含 `locator`（页码/区块/段落，如 `p3.col2.b12`）与 `quote`（逐字原文），可加 `page`/`type`；
  - `evidence_map`：细粒度证据表（见 references/evidence-schema.md），每条含 `claim_id`/`claim`/`scope`/`value`/`provenance`/`locator`/`quote`/`confidence`/`status`；
  - `uncertainty`：对象，含 `not_reported`/`conflicts`/`low_confidence` 三个数组；
  - `pending_human`：需人工接管条目数组；
  - `errors`/`degradations`/`limitations`：异常与降级记录；
  - `change_log`：数组，按时间记录每次落盘与改动。
- 除 result.json 外可产出 `report.md`（复现报告）、`parameters.md`（参数复原表）、`comparison.md`（结果对比与归因表）等可编辑产物；`result.json` 为硬性必需。
- 关键结论、数值、图元必须能回到材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先运行 bootstrap 落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `bootstrap.py` 写 `/app/output/result.json` 骨架 + `/app/work/manifest.json` |
| 1 提取与材料定位 | 3–12 min | ≤24 | PDF/代码/日志 + 骨架 | 文本提取、阅读顺序、`full_text.md`、`structure.json` 初稿、参数与指标候选清单 |
| 2 参数复原与运行 | 12–14 min | ≤30 | 初稿 + task.md | 复原参数、记录环境、运行两份候选方法、记录日志与退出码、`parameters.md`/`comparison.md` |
| 3 归因与定稿 | 14–15 min | — | result.json | `verify.py` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别材料，运行 bootstrap；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 pdf-text-tool 逐页提取文本与坐标块（bbox），转成 `page/x0/top/x1/bottom/text` JSONL 块格式还原阅读顺序、分离页眉页脚；扫描件用 pdf-render-tool + ocr-tool，标 `source=ocr`。代码与日志按仓库实际文件读，不按领域标签补造。
- 阶段 2：按 `output_contract` 逐字段填值；每个参数区分 `paper_declared`/`code_inferred`/`self_set`/`not_reported` 四类来源；每条结论回填 locator+quote。运行两份方法前记录环境快照（依赖版本、随机种子、系统设置），结果对比写明口径、容差与统计方式。
- 阶段 3：`python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json`；退出码非 0 时修复后重跑。每次落盘前更新 `change_log`；重复运行结果一致（确定性，无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且合法；含 case_id、status、全部 output_contract 字段、primary_artifacts、sources、evidence_map、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 材料定位齐：论文声明的代码/数据/参数/依赖/许可证定位到具体版本，缺失项显式登记到 `uncertainty.not_reported`（找得齐）。
- [ ] 参数复原对：每个关键参数有取值依据与四类来源，正文/附录/代码默认值冲突均记录并标 `source_conflict`（跑得对）。
- [ ] 结果比较清：两份方法输出与论文关键指标对齐，口径、容差、统计方式明确，偏差落在事前容差内或如实标超出（对得上）。
- [ ] 差异归因实：每条差异归因到环境/数据/实现/论文描述不足四类之一，附 locator+quote 可复核（讲得清）。
- [ ] 证据溯源：evidence_map 每条结论都带 locator + 逐字 quote；读不出的部分如实标 `extraction_failed`（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`evidence.py --help`、`verify.py --help`、`selftest.py` 各跑一遍，verify 退出码 0（运行稳定性）。

## 6. 降级策略
- 缺材料或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 仓库不可访问、依赖冲突、算力不足、数据需申请、评价脚本缺失、结果对不上：分别记入 `pending_human`，原因与接管位置清楚。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留空产物：骨架已在阶段 0 落盘，异常只做增量标注。
