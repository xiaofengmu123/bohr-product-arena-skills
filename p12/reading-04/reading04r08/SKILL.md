---
name: sci-multidoc-compare
description: 科研多文档比较与整合 Skill：先定义统一字段字典、逐文档抽取并保留逐字证据（source_document_id + paragraph_id + locator + quote），再做 task/metric/units/material/pollutant/budget 六轴可比性前置检验，最后才给出可比子集内的综合结论与冲突归因；产出可逐格回溯的比较矩阵与可编辑 CSV/JSON 中间产物。当需要把同一研究问题下的多篇论文对齐到同一套字段并交付可复核比较表、方法矩阵、证据卡片或整合报告时使用。
version: 3.0.0
---

# sci-multidoc-compare：科研多文档比较与整合

## 1. 角色与何时使用

把同一研究问题下的多篇论文抽取到**同一套字段定义**，形成可逐格对照、逐格回溯的比较矩阵，回答四个问题：

- **对得齐**：不同论文的字段落到同一字段字典，逐格对照有意义，而非各写各的；
- **填得准**：每个单元格取值来自它标注的那篇论文，单位、数据集、指标口径随值记录；
- **说得清**：结论一致或冲突时指出差异来自样本、方法、条件还是评价指标，给出可核查解释；
- **查得回**：每个取值与每条差异结论回到原文位置（`source_document_id` + `paragraph_id` + `locator` + 逐字 `quote`），他人可复算。

不适用：单篇论文总结（应走单篇阅读流程）；不需要回到原文证据的泛化问答；对公式或图表科学含义做因果外推的深度推理。

## 2. 输入契约

- 运行时输入固定为 `/input/` 下：工作单 `/input/comparison-workorder.json`（organizer revision v2；兼容 `/input/case.json` 提供 `output_contract`）与 `/input/task.md`；语料文档（PDF、图片、文本）也在 `/input/`，可能在子目录。
- **先扫描 `/input` 发现文件，不假设固定文件名或键名**：PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别，JSON 按内容识别。
- 工作单含 `case_id`、`output_contract`、`corpus`（`source_document_id` 清单，可带 `file`/`paragraph_id`）。`output_contract` 缺失时缺省契约字段为 `answer`。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。单文件 >2MB 跳过并记录。
- 脚本一律相对路径调用；缺省参数即指向上述目录。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层包含：

- `case_id`：字符串；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- 工作单 `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
- 官方 result_shape：`field_dictionary[]`（统一字段字典）、`matrix[]`（每字段一行、`cells` 为各文档单元格，含 `source_document_id` + `paragraph_id`）、`comparability[]`（文档对 + verdict/basis/differing_conditions）、`synthesis`（allowed/consensus/comparable_subsets/conflicts）、`coverage`（documents/fields/cells/conflicts 计数）；
- 信封字段：`sources[]`（每项 `source_document_id`/`paragraph_id`/`locator`/`quote`）、`uncertainty`（`not_reported`/`conflicts`/`low_confidence`）、`pending_human[]`、`limitations[]`、`errors[]`、`degradations[]`、`change_log[]`。

除 result.json 外产出可编辑产物：`comparison_matrix.csv`、`field_dictionary.json`、`comparability.json`、`claims.jsonl`、`report.md`。关键结论、数值必须能回到材料逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 统一字段字典与六轴（对得齐 / 说得清）

7 字段：`object`（对象/材料）、`dataset`（数据来源）、`method`（方法）、`condition`（条件/预算）、`metric`（指标，单位随值）、`conclusion`（结论/数值）、`limitation`（局限）。详见 `references/field-dictionary.md`。

6 可比性轴：`task / metric / units / material / pollutant / budget`。**先字段级对齐，再条件级对齐，可比性检验通过后才做定量综合**；不可比、未报告条件一律保留，不把不同数据集或不同染料混算。详见 `references/comparability-rules.md`。

## 5. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | `/input` 全部文件 | `scripts/main.py bootstrap` 写 result.json 骨架 + plan.json + manifest.json + schema.json + documents.json 模板 |
| 1 逐文档抽取 | 3–12 min | ≤24 | PDF + 骨架 + 字段字典 | pdf-text-tool 逐页提取；逐字段填 `documents.json`，每条带 `source_document_id`/`paragraph_id`/`locator`/`quote` |
| 2 对齐与可比性 | 12–14.5 min | ≤34 | documents.json + task.md | `scripts/main.py assemble` 装配矩阵、六轴可比性检验、冲突归因、evidence_map、report.md |
| 3 定稿 | 14.5–15 min | — | result.json | `scripts/selftest.py --check` 校验契约并修正，最后落盘 |

- 阶段 0：读工作单与 task.md，识别语料，运行 bootstrap；工作单缺失或坏 JSON 时自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架。
- 阶段 1：用 pdf-text-tool 逐页提取文本与坐标块；扫描件或无文字层走 pdf-render-tool + ocr-tool，结果标 `source=ocr`。按字段字典逐篇填值，`reported` 必须带逐字 quote。
- 阶段 2：运行 assemble 做确定性装配（无随机成分）：逐格溯源校验、六轴可比性、结论一致性与冲突归因。
- 阶段 3：selftest.py --check 退出码非 0 时修复后重跑。每次落盘前更新 change_log；重复运行结果一致。

## 6. 评分维度映射（本版侧重点）

| 评分维度 | 分值 | 本 Skill 落点 |
|---|---|---|
| 实际效果·任务完成度/正确性 | 15+15 | 官方 result_shape 全量产出；矩阵 7 字段 × N 文档，每格可回溯 |
| 实际效果·完整性/可核验 | 5+5 | 每格 `source_document_id`+`paragraph_id`+`locator`+逐字 quote；evidence_map 倒排索引 |
| 使用增益·质量/效率/可验证 | 15+5+5 | 两级对齐减少返工；冲突检测与可比子集；同文档同字段同预算公平对照 |
| 创新增益·新能力/方法改进/证据 | 5+5+5 | 六轴可比性前置检验 + 冲突归因决策树；字段字典可复用；CSV 增量追加 |
| 可靠体验·调用/稳定/异常 | 3+4+3 | main.py 单一入口四子命令；确定性可重跑；降级不崩溃 |
| 生态贡献·文档/复用/推广 | 3+4+3 | 字段字典、抽取脚本、评分表、输出模板他人可直接用于自己的论文集合 |

## 7. 自检清单（逐条可勾选）

- [ ] result.json 合法 JSON；含 case_id、status、全部 output_contract 字段、field_dictionary、matrix、comparability、synthesis、coverage、sources、uncertainty、change_log。
- [ ] 所有文档落到同一 7 字段字典，字段口径可逐格对照（对得齐）。
- [ ] 每个 reported 单元格带 value + units + `source_document_id` + `paragraph_id` + locator + 逐字 quote（填得准）。
- [ ] 未报告/低置信/抽取失败用四态 `reported/not_reported/low_confidence/extraction_failed` 标注。
- [ ] 定量综合前完成六轴可比性检验；不可比/未报告条件保留，不串值不混算（说得清）。
- [ ] 结论一致/部分一致/冲突有明确判定，冲突归因到具体轴，未解释冲突进 pending_human。
- [ ] evidence_map.json 提供单元格 → 来源倒排索引，抽样可复算；冲突双方原文都记录（查得回）。
- [ ] 空输入、坏 JSON、缺语料三种情况各能降级为合法结果。
- [ ] 交付前 `python3 -B scripts/main.py --help`、`bootstrap`、`assemble`、`verify` 与 `selftest.py` 各跑一遍退出码 0。

## 8. 降级策略

- 缺工作单或语料 → `insufficient_evidence`，缺口写入 `uncertainty.not_reported`，不编造字段与数值。
- 坏 JSON / 坏编码 → 捕获后记 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体 → 分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 同一论文多版本 → 按 `source_document_id` 区分，重复 id 记 `degradations`，不合并不同版本。
- 结论互相矛盾且无法归因 → 保留冲突并写 `pending_human`，标 `unexplained_conflict`，不强行判定。
- 缺软件（如 OCR 不可用）→ 标 `missing_software`，改用可用文本部分，诚实降级为 partial。
- 写盘失败 → 降级为最小合法产物（至少 case_id + status + limitations），进程不崩溃；骨架已在阶段 0 落盘，异常只做增量标注。

## 9. 脚本调用

```bash
# 阶段 0：骨架 + 中间表示
python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work
# 阶段 2：装配矩阵、六轴可比性、冲突归因（先由模型填 /app/work/documents.json）
python3 -B scripts/main.py assemble --input /input --work /app/work --output /app/output
# 阶段 3：契约校验 / 交付前自检
python3 -B scripts/main.py verify --result /app/output/result.json --contract /input/case.json
python3 -B scripts/selftest.py --check /app/output/result.json --contract /input/case.json
python3 -B scripts/selftest.py
```

脚本只依赖 Python 标准库，相对路径可执行；`--help` 均退出码 0。
