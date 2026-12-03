---
name: sci-formula-reasoning
description: 科研论文公式解析与数学推理 Skill：从 PDF 与 publisher MathML 还原公式 LaTeX、变量表、推导步骤与数值核验，每个结论带 locator+逐字 quote；缺数据/缺软件显式记入 limitations 与 uncertainty，不编造、不反推公式、不把未知填 0。用于公式识别、变量解释、推导说明与数值核验类科研阅读题。
version: 1.0.0
---

# sci-formula-reasoning：科研公式解析与数学推理

## 1. 角色与何时使用
本 Skill 把科研材料中的公式转成可复核的结构化结果，围绕四个目标：**认得准**（符号/上下标/括号层级/希腊字母/单位完整还原）、**讲得清**（每个符号有可指回原文的定义、取值、单位，并标注证据层级）、**推得顺**（关键推导拆成可检查步骤并标明假设/近似/边界条件）、**算得回**（可计算公式代入复算，发现符号/单位/数量级错误）。
适用：公式转 LaTeX、变量表、推导分步解释、数值核验、结果复核与知识结构化。
不适用：无需回到原文证据的泛化问答；用常识替代原文定义的猜测（本题要求逐字溯源）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`；科研材料（PDF、图片、`artifacts/*.xml`）也在 `/input/` 下，可能在子目录。
- 先运行 `scripts/main.py bootstrap` 扫描 `/input` 发现文件，不假设固定文件名/键名；PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG/GIF 魔数识别，XML 按 `<` 开头识别。
- **三种案例结构**：C01、C03 提供 `artifacts/publisher-source.xml`（出版商 XML 原样副本）与 `artifacts/source-formulas.xml`（公式节点派生子集，保留 MathML 分式、上下标与来源 ID）；C02 原快照**没有公式表示、没有逐条预测、没有可复算原始数据**——见第 7 节降级规则。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- 脚本一律用相对路径调用：`python3 -B scripts/main.py <子命令> ...`。

## 3. 输出契约
- **必须**产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`（字符串）；
  - `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - case.json `output_contract` 的**全部字段**（原样键名铺到顶层，缺值给 `null`/`[]`，未知字段保留）；
  - `main_outputs`：`formulas` / `variable_table` / `derivation_steps` / `verification` 四类主产物；
  - `sources`：数组，每项含 `locator`（如 `p3.col1.b12` 或公式来源 ID）与 `quote`（逐字原文），可加 `page`/`type`；
  - `uncertainty`：`not_reported` / `conflicts` / `low_confidence` / `unverifiable` 数组 + `missing_formula_representation` 布尔；
  - `pending_human`、`limitations`、`degradations`、`errors`、`change_log`（按时间记录每次落盘）。
- 除 result.json 外可产出 `report.md`（人类可读摘要）、`full_text.md`（阅读顺序正文）、`structure.json`（章节/公式/元数据）、`formulas.json`（公式表）；`result.json` 为硬性必需。
- 每个关键结论、数值、图元必须能回到材料逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。详细 schema 见 `references/formula-conventions.md`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。任何中途异常都不许留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `main.py bootstrap` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 提取与版式 | 3–12 min | ≤24 | PDF + XML | pdf-text-tool 块、`main.py extract`、`full_text.md`、`structure.json`、`formulas.json` |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 output_contract、变量表/推导/核验、`report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | `main.py verify` 自检修正、最后落盘 |

- 阶段 0：读 case.json 与 task.md，运行 `main.py bootstrap`；坏 JSON 自动降级 `input_error`、空输入降级 `insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页提取文本与坐标块，转成 JSONL 块格式 `{page,x0,top,x1,bottom,text}` 存到 `/app/work/blocks.jsonl`；扫描件或无文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。再运行 `main.py extract`：解析 MathML→LaTeX（保留分式/上下标/括号/希腊字母/单位）、还原多栏阅读顺序、生成全文与结构。
- 阶段 2：按 output_contract 逐字段填值；变量表逐符号回填定义/单位/取值范围并标证据层级；推导写清假设/近似/边界条件与跨公式依赖；可计算公式用 `main.py recompute` 代入复算并记录中间值与 match 状态。
- 阶段 3：`python3 -B scripts/main.py verify --input /input/case.json --output /app/output/result.json`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性布局，无随机成分）。

## 5. 核心方法：四个能力 + 证据分层
- **认得准**：公式以 `source-formulas.xml` 的 MathML 为权威结构化来源；MathML 缺失时才从 PDF 文字层识别，且标 `source=pdf_text`、`low_confidence`，不把图像像素反推成公式。
- **讲得清**：变量表每项带 `symbol / latex / definition / definition_tier / unit / range / first_defined_at`。证据层级四态：`source_defined`（原文定义，有 locator+quote）、`context_inferred`（上下文推断，记录推断依据）、`common_knowledge`（常识/标准记号，不冒充原文事实）、`not_reported`（写入 uncertainty）。
- **推得顺**：推导步骤每项带 `step / from_formula / to_formula / assumption / approximation / boundary_condition / evidence`，标出跨公式引用依赖。
- **算得回**：可计算公式由 Agent 忠实翻译为纯算术表达式 `expression` 并记录 `substitutions` 与 `expected_value`，`main.py recompute` 用安全求值器复算，写回 `computed / abs_error / match`；仅允许 `+ - * / ** // % () 变量名`，禁止任意代码执行。
- 关键结论、数值、图元必须带 `locator + quote`；冲突两项都记录并标 `source_conflict`。

## 6. 自检清单（交付前逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、main_outputs、sources、uncertainty、pending_human、limitations、change_log（调用与易用）。
- [ ] 公式 LaTeX 与原文符号/上下标/括号层级/希腊字母/单位一一对应，MathML 分式与上下标被保留（认得准）。
- [ ] 变量表逐符号有定义/单位/取值范围与证据层级，原文定义可指回 locator+quote，未报告项不编造（讲得清）。
- [ ] 推导步骤标明假设/近似/边界条件与跨公式依赖，每步可指回原文（推得顺）。
- [ ] 可计算公式已代入复算并记录 computed/match/中间值，不成立的代入记录原因（算得回）。
- [ ] 正文逐字提取不丢行不丢段，页眉页脚与脚注未混入正文，多栏按版面顺序输出（提得全、排得对）。
- [ ] sources 每项有 locator + 逐字 quote；冲突来源都记录 `source_conflict`（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] C02 类缺公式表示时不反推公式、不把未知填 0，状态为 partial/insufficient_evidence（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `scripts/selftest.py` 全部 PASS，且 `main.py --help`、各子命令 `--help`、verify 退出码 0（运行稳定性）。

## 7. 降级策略（本版重点：limitations/uncertainty 显式化）
- **缺公式表示**（C02 分支）：检测到无 MathML 公式节点即置 `uncertainty.missing_formula_representation=true` 并加 `limitations.missing_formula_representation`；可核对原文明确指标与条件，但需要缺失公式对象的推导/复算必须 `status=partial` 或 `insufficient_evidence`；**不得反推公式、不得把未知填 0**。
- **缺数据/缺单位/符号歧义**：写入 `uncertainty.not_reported` / `low_confidence`，不按常识补全后冒充原文；`pending_human` 列出人工接管位置。
- **缺软件**（OCR 不可用、无文字层扫描件）：标 `limitations`（`scanned`、`missing_software`），改用 pdf-text-tool 可用部分，诚实降级 `partial`。
- **坏 JSON/坏编码**：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- **加密 PDF/图片型表格/乱码字体**：分别标 `limitations`（`encrypted`、`image_table`、`garbled_font`）与人工接管位置，不猜测补齐。
- **写盘失败**：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留空产物：骨架已在阶段 0 落盘，异常只做增量标注。
