---
name: sci-formula-math
description: 科研文献公式解析与数学推理 Skill：把论文公式（MathML/XML 与 PDF 文本）转成可复核的结构化中间表示（plan / formula_model / symbol_table / derivation_model / verification_model），逐符号溯源（locator + 逐字 quote）并区分原文定义、上下文推断与常识补充，支持安全数值代入复算与符号一致性检查，缺失材料诚实降级。适用于公式转 LaTeX、变量表、推导分步解释、数值核验与结果复核任务。
version: 1.0.0
---

# sci-formula-math：公式解析与数学推理

## 1. 角色与何时使用
本 Skill 把一篇科研材料中的公式解析为「认得准、讲得清、推得顺、算得回」的可复核结果：完整还原上下标、括号层级、分式、希腊字母与单位；为每个符号给出可回到原文的定义/单位/取值范围，并区分来源；把关键推导拆成可检查步骤并标明假设、近似与边界；对可计算公式做安全的数值代入复算，暴露符号、单位、数量级错误。
适用：公式转 LaTeX 或等价结构化表达、变量表构建、推导分步解释、符号一致性检查、数值核验、结果复核与复用。
不适用：无需回到原文证据的泛化问答；无法从材料获得任何公式/定义的纯臆测任务（此时应返回 insufficient_evidence）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；材料在 `/input/` 下，可能在子目录，包括论文 PDF、`publisher-source.xml`（原始出版商 XML）、`source-formulas.xml`（MathML 公式节点子集，保留分式/上下标与来源 ID）等。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别，XML 按 `<?xml`/扩展名识别。
- 工作目录 `/app/work`（临时），最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名、原样回填。
- 脚本一律相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约
- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`：字符串；`status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
  - 主产物字段 `formulas` / `variables` / `derivations` / `verification`（结构化结果内联）；
  - `artifacts`：各可编辑产物的相对路径（`plan.json`、`formula_model.json`、`symbol_table.json`、`derivation_model.json`、`verification_model.json`、`report.md`）；
  - `sources`：数组，每项含 `locator`（如 `source-formulas.xml#eq3`、`p3.col2.b12`）与 `quote`（逐字原文），可加 `page`/`type`；
  - `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
  - `pending_human`：需要人工接管的项；`errors` / `degradations` / `limitations` 数组；
  - `change_log`：数组，按时间记录每次落盘与改动。
- 关键结论、每个符号定义、每步推导与每次数值代入都必须能指回材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进，任何异常不留空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架与计划 | 0–3 min | ≤4 | /input 全部文件 | `bootstrap.py` 写 result.json 骨架 + `plan.json` + `/app/work/manifest.json` |
| 1 提取与建模 | 3–10 min | ≤16 | PDF + XML + 骨架 | pdf-text-tool 取正文（含坐标块）；`formula_parse.py parse` 写 `formula_model.json`、`symbol_table.json`、`verification_model.json` |
| 2 填语义与核验 | 10–14 min | ≤36 | 初稿 + task.md | 逐字段填 output_contract；补变量定义/单位/范围（逐字 quote）；推导步骤；`formula_parse.py verify` 数值复算；`report.md` |
| 3 自检与定稿 | 14–14.5 min | ≤6 | result.json | `selftest.py` 自检并修正 |
| 4 收尾 | 14.5–15 min | ≤2 | 全部产物 | 最终落盘、更新 change_log、确认退出码 0 |

- 阶段 0：读 case.json 与 task.md，识别材料，运行 bootstrap；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：优先解析 XML/MathML（结构保真，确定性）；无 XML 时用 pdf-text-tool 逐页提取文本与坐标块还原公式；扫描件/无文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：按 output_contract 逐字段填值，每条结论回填 locator + quote；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- 阶段 3：`python3 -B scripts/selftest.py --output /app/output`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；布局与公式转换完全确定性，无随机成分。

## 5. 中间表示与可复核（本版核心设计）
不直接跳到最后答案，而是产出可独立校验、可复跑的分层中间产物，使「结论—证据—复算」链路完整：

- `plan.json`（计划层）：案例 ID、材料清单、契约字段、阶段计划、证据策略、目标公式/符号/推导/核验清单与假设记录——先记录「打算做什么、材料有什么」，把任务与证据范围显式分开。
- `formula_model.json`（结构层）：每个公式的 `source_id`、`latex`、结构树（`type/role/path/text`，标注 msup/msub/mfrac/mtable 等节点）、符号出现表（符号+角色+路径）、括号/分式配平校验结果。
- `symbol_table.json`（符号层）：每个符号的 `symbol/latex/definition/unit/range/first_locator/provenance/quote`；`provenance` 三态：`source`（原文定义）、`context`（上下文推断）、`common`（常识补充），后两类不得伪装成原文定义。
- `derivation_model.json`（推导层）：每步含 `formula_refs`、`step`、`assumption`、`approximation`、`boundary`、`depends_on`、`status`，读者可判断「这一步为何成立」。
- `verification_model.json`（核验层）：`expression/values/units/expected/actual/abs_error/match/error_type`，由脚本实际计算，不靠断言。

## 6. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、主产物、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 公式结构完整还原：上下标、括号层级、分式、矩阵、希腊字母不错位、不合并、不丢项（认得准）。
- [ ] 每个符号有 definition/unit/range/locator/quote，provenance 明确区分 source/context/common（讲得清）。
- [ ] 推导拆成可检查步骤，标注假设、近似、边界与跨公式依赖（推得顺）。
- [ ] 可计算公式都经 `formula_parse.py verify` 实际代入复算，记录中间值、误差与成立范围（算得回）。
- [ ] 每个结论/数值/符号可指回 locator + 逐字 quote；冲突来源都记录并标 `source_conflict`（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/bootstrap.py --help`、`formula_parse.py --help`、`selftest.py` 各跑一遍退出码 0（运行稳定性）。

## 7. 降级策略
- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造公式、变量定义或数值。
- 缺 MathML/XML（如 C02 无公式表示分支）：可核验明确指标与条件；缺失对象的推导/复算标 `partial` 或 `insufficient_evidence`，**不得反推公式、不得把未知填 0**，将缺口写入 `limitations`。
- 坏 JSON 或坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型公式、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_formula`、`garbled_font`）与人工接管位置，不猜测补齐。
- 公式歧义/符号多义/单位缺失/代入无解：标 `low_confidence` 或 `ambiguous_symbol`、`missing_unit`、`no_solution`，写入 `pending_human`，不强行给唯一答案。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。

## 8. 边界
- 本 Skill 只做「结构提取 + 符号溯源 + 可检查推导 + 数值复算」，不追求完整符号计算系统；一个案例聚焦声明的公式目标，覆盖目标公式的变量表、推导、边界与核验，而非泛化全篇。
- 无真实材料时输出「材料不足」而非示例填充；不虚构 DOI、引用、数值或运行记录。
