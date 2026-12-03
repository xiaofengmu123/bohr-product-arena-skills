---
name: sci-doc-compare
description: 科研多文档比较与整合 Skill：统一字段定义、逐文档抽取并保留逐字证据（locator+quote）、可比性前置检验、结论一致性与冲突归因，产出可逐格回溯的比较矩阵与结构化中间产物（plan.json/schema.json/documents.json/comparison_matrix.json/evidence_map.json/conflicts.json）。当需要把同一研究问题下的多篇论文对齐到同一套字段并交付可复核的比较表、方法矩阵、证据卡片或整合报告时使用。
version: 2.0.0
---

# sci-doc-compare：科研多文档比较与整合

## 1. 角色与何时使用

把同一研究问题下的多篇论文，抽取到**同一套字段定义**上，形成可逐格对照、逐格回溯的比较矩阵，并回答四个问题：

- **对得齐**：不同论文的字段落到同一字段字典，逐格对照有意义；
- **填得准**：每个单元格取值来自它标注的那篇论文，单位、数据集、指标口径随值记录；
- **说得清**：结论一致或冲突时，指出差异来自样本、方法、条件还是评价指标，给出可核查解释；
- **查得回**：每个取值与每条差异结论回到原文具体位置（locator + 逐字 quote），他人可复算。

不适用：单篇论文总结（应走单篇阅读流程）；不需要回到原文证据的泛化问答；对公式或图表科学含义做因果推断的深度推理（本题按字段与结论结构识别，不做因果外推）。

## 2. 输入契约

- 运行时输入固定为 `/input/` 下：工作单 `/input/comparison-workorder.json`（organizer revision v2，兼容 `/input/case.json`）与 `/input/task.md`；语料文档（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- **先扫描 `/input` 发现文件，不假设固定文件名或键名**：PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别，JSON 按内容识别。
- 工作单含 `case_id`、`output_contract`、`corpus`（`source_document_id` 清单）。`output_contract` 缺失时缺省契约字段为 `answer`。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。单文件 >2MB 跳过并记录。
- 脚本一律相对路径调用，缺省参数即指向上述目录。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- 工作单 `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
- `comparison`：`common_fields`（字段字典）、`comparability_axes`、`matrix`（行=文档、列=统一字段）、`synthesis`（可比子集、consensus、conflict_attribution）；
- `sources`：数组，每项含 `source_document_id`、`locator`、`quote`（逐字原文）、`field`，可加 `page`/`type`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：需人工接管的点；`limitations` / `errors` / `degradations`；
- `change_log`：数组，按时间记录每次落盘与改动。

除 result.json 外，产出 `report.md`（人类可读摘要）与下述中间产物。关键结论、数值、图元必须能回到材料逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 中间表示（本版核心设计：中间表示与可复核）

| 产物 | 位置 | 作用 |
|---|---|---|
| `plan.json` | `/app/work/` | 执行计划：字段字典 + 语料清单 + 可比性轴 + 分步预算，先于抽取固化 |
| `schema.json` | `/app/work/` | 独立字段字典（7 字段 + 6 可比性轴），供脚本校验与复用 |
| `manifest.json` | `/app/work/` | 输入清单与识别结果（哪些是 PDF/工作单/任务） |
| `documents.json` | `/app/work/` | 逐篇归一记录：每字段 `value + unit + locator + quote + status` |
| `comparison_matrix.json` | `/app/work/` | 对齐矩阵 + 逐轴可比性标志 |
| `evidence_map.json` | `/app/work/` | 单元格 → 来源定位的倒排索引（查得回） |
| `conflicts.json` | `/app/work/` | 冲突与归因明细 |

字段字典 7 字段：`object`（对象/材料）、`dataset`（数据来源）、`method`（方法）、`condition`（条件/预算）、`metric`（指标，单位随值）、`conclusion`（结论/数值）、`limitation`（局限）。可比性轴 6 项：`task / metric / units / material / pollutant / budget`。**先做字段级对齐，再做条件级对齐，可比性检验通过后才做定量综合**；不可比、未报告的条件一律保留，不把不同数据集或不同染料混算。

## 5. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | `/input` 全部文件 | `scripts/bootstrap.py` 写 result.json 骨架 + plan.json + manifest.json + schema.json |
| 1 逐文档抽取 | 3–12 min | ≤24 | PDF + 骨架 + 字段字典 | pdf-text-tool 逐页提取；逐字段填值写 `documents.json`，每条带 locator+quote |
| 2 对齐与可比性 | 12–14.5 min | ≤34 | documents.json + task.md | `scripts/compare.py` 装配矩阵、可比性检验、冲突归因、evidence_map、report.md |
| 3 定稿 | 14.5–15 min | — | result.json | `scripts/selftest.py --check` 校验契约并修正，最后落盘 |

- 阶段 0：读工作单与 task.md，识别语料，运行 bootstrap.py；工作单缺失或坏 JSON 时脚本自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架。
- 阶段 1：用 pdf-text-tool 逐页提取文本与坐标块（bbox）；扫描件或无文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。按字段字典逐篇填 `documents.json`，reported 值必须带 locator + 逐字 quote。
- 阶段 2：运行 compare.py 做确定性装配（无随机成分）：校验每单元格溯源、逐轴可比性检验、结论一致性判定与冲突归因。
- 阶段 3：selftest.py --check 退出码非 0 时修复后重跑。每次落盘前更新 change_log；重复运行结果一致。

## 6. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、comparison、sources、uncertainty、change_log（调用与易用）。
- [ ] 所有文档落到同一字段字典，字段口径可逐格对照（对得齐）。
- [ ] 每个 reported 单元格带 value + unit + locator + 逐字 quote，来源文档 id 正确（填得准）。
- [ ] 未报告/低置信/抽取失败用四态 `reported / not_reported / low_confidence / extraction_failed` 标注（完整性）。
- [ ] 定量综合前完成 task/metric/units/material/pollutant/budget 逐轴可比性检验（说得清）。
- [ ] 结论一致/部分一致/冲突有明确判定，冲突归因到具体轴，未解释冲突进 pending_human（说得清）。
- [ ] evidence_map.json 提供单元格 → 来源定位倒排索引，抽样可复算（查得回）。
- [ ] 冲突来源两项都记录并标 source_conflict，不静默择一（可核验性）。
- [ ] 空输入、坏 JSON、缺语料三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/bootstrap.py --help`、`compare.py --help`、`selftest.py --check` 各跑一遍退出码 0（运行稳定性）。

## 7. 降级策略

- 缺工作单或语料：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造字段与数值。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_table`、`garbled_font`）与人工接管位置，不猜测补齐。
- 同一论文多版本：按 `source_document_id` 区分，重复 id 记入 `degradations`，不合并不同版本。
- 结论互相矛盾且无法归因：保留冲突并写 `pending_human`，标 `unexplained_conflict`，不强行判定。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用可用文本部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 8. 脚本调用

```bash
# 阶段 0：骨架 + 中间表示
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
# 阶段 2：装配矩阵、可比性检验、冲突归因（先由模型写 /app/work/documents.json）
python3 -B scripts/compare.py --input /input --work /app/work --output /app/output
# 阶段 3：契约校验 / 交付前自检
python3 -B scripts/selftest.py --check /app/output/result.json --contract /input/case.json
python3 -B scripts/selftest.py
```

脚本只依赖 Python 标准库，相对路径可执行；三个脚本 `--help` 均退出码 0。
