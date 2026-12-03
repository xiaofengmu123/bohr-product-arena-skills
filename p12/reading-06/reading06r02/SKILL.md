---
name: sci-repro-verify
description: 论文复现与方法验证 Skill：把材料定位、环境配置、参数复原、代码运行、结果比较、差异归因与复现结论七步工作流固化为可复核的结构化产物；每个关键结论带 locator+quote 逐字溯源，时间预算分阶段、前 3 分钟先落盘 partial 骨架再增量改进。适用于需要围绕科研论文做复现核验、参数/指标验算与差异归因的阅读任务。
version: 1.0.0
---

# sci-repro-verify：论文复现与方法验证

## 1. 角色与何时使用
本 Skill 把一次“论文复现与方法验证”组织成可复核、可重跑、可诚实降级的闭环。适用：读取固定科研材料（论文 PDF、代码仓库文件、训练日志、参数表、图表），完成材料定位、环境配置、参数复原、代码运行、结果比较、差异归因、复现结论中的全部或若干环节，并把结论回到原文页码/区块/行号证据的任务。
不适用：与原文证据无关的纯生成问答；需要凭空补出论文未报告数值的场景（必须记 `not_reported`，禁止编造）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`（本次案例说明）；科研材料（PDF、图片、文本、代码、日志、表格）同在 `/input/`，可能在子目录。
- 先扫描 `/input` 发现全部文件，不假设固定文件名或键名；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG/GIF 魔数识别，代码/表格按扩展名识别，文本按可解码探测。
- `case.json` 可能缺 `output_contract`：缺省按单字段 `answer` 处理；契约字段原样保留键名，未知键不删不改名。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- 脚本一律用相对路径调用（见第 7 节）。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层包含：
- `case_id`：字符串；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- `output_contract` 的**全部字段**（原样键名；未完成给 `null`/`[]`，未知字段保留）；
- `sources`：数组，每项含 `locator`（页码/区块/表格/日志行，如 `paper.pdf#p5.tab2.row3`）与 `quote`（逐字原文），可加 `type`/`basis`；
- `uncertainty`：对象，含 `not_reported`/`conflicts`/`low_confidence` 三个数组；
- `pending_human`：数组，列出需人工接管的事项；
- `change_log`：数组，按时间记录每次落盘与改动。
可另产出 `report.md`（复现报告）、`full_text.md`、`compare_result.json`（指标对比）、`environment.json`（环境快照）、`params.json`（参数表）等可编辑产物；`result.json` 为硬性必需。
关键数值、参数、结论必须能回到材料中的逐字片段；同一指标多来源不一致时两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版合法 result.json 骨架，之后只做增量改进。** 每个阶段结束都要保证 `/app/output/result.json` 仍是合法 JSON（可随时被 verify.py 校验）。

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架（早落盘） | 0–3 min | ≤6 | /input 全部文件 | `python3 -B scripts/bootstrap.py` 写 result.json 骨架 + /app/work/manifest.json |
| 1 提取与定位 | 3–12 min | ≤24 | PDF/材料 + 骨架 | 文本提取、证据 map、full_text.md、params.json 初稿 |
| 2 填字段与对比 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 output_contract、scripts/compare.py 结果、report.md |
| 3 校验与定稿 | 14.5–15 min | — | result.json | `python3 -B scripts/verify.py` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别材料；运行 bootstrap.py。case.json 缺失/坏 JSON/超限时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页提取文本与坐标块（bbox），还原阅读顺序；扫描件用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。把材料中的代码/参数/日志行定位到 `locator`。
- 阶段 2：按 output_contract 逐字段填值；参数区分三类依据（论文明确给出 `paper_stated`、从代码/日志推断 `code_inferred`、自行设定 `self_set`）；数值对比用 compare.py 按事前容差判定 within/outside，差异归因到环境/数据/实现/描述不足。
- 阶段 3：verify.py 退出码非 0 时修复后重跑；每次落盘前更新 change_log；重复运行结果一致（确定性、无随机成分）。

## 5. 自检清单（对照评分维度逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 前 3 分钟已落盘骨架，change_log 首条为 bootstrap 且有时间戳（早落盘）。
- [ ] 材料齐全：代码、数据、参数、依赖、许可证逐项定位到版本，缺失项显式登记为 not_reported（找得齐）。
- [ ] 环境与关键参数按论文复原，区分 paper_stated / code_inferred / self_set，未按论文默认值随手设置（跑得对）。
- [ ] 复现指标与论文值可比，口径/容差/统计方式写明，偏差落在事前声明容差内（对得上）。
- [ ] 差异归因到环境/数据/实现/描述不足等具体原因，结论可被独立复核（讲得清）。
- [ ] 每个数值/参数/结论都有 locator + 逐字 quote；冲突来源标 source_conflict（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件/缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各降级为合法结果（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`verify.py --help`、`compare.py --help` 与 `verify.py --selftest` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略
- 缺材料或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造参数与数值。
- 坏 JSON/坏编码/单文件 >2MB：捕获后记入 `errors`/`degradations`，继续处理其余材料；超限文件跳过并记录。
- 加密 PDF、扫描件无文字层、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR/运行环境不可用）：标 `missing_software`/`environment_unavailable`，用已有部分诚实降级为 `partial`。
- 代码无法运行：记录命令、报错与失败点，结论标 `not_reproduced`/`environment_blocked`，不伪造运行日志。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 脚本用法速查
```bash
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
python3 -B scripts/compare.py --spec /app/work/compare_spec.json --output /app/work/compare_result.json
python3 -B scripts/compare.py --init /app/work/compare_spec.json   # 生成空对比模板
python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
python3 -B scripts/verify.py --selftest
```
三个脚本仅依赖 Python 标准库，参数可缺省（默认 /input、/app/output、/app/work），相对路径调用保证在 Harness 内可执行。
