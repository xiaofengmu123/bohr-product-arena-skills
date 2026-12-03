---
name: sci-formula-reading
description: 科研论文公式结构解析与数学推理复核 Skill。以 MathML 为结构事实，把公式还原为可复核的 LaTeX + 符号表 + 推导步骤 + 数值核验，每条结论回到原文 source_id/locator 与逐字证据；对缺失对象诚实降级，绝不反推或补造。适用于需要"认得准、讲得清、推得顺、算得回"的科研公式阅读与核验任务。
version: 2.0.0
---

# sci-formula-reading：公式结构解析与数学推理复核

## 1. 角色与何时使用
本 Skill 把科研材料中的公式解析为**可复核的结构化结果**：结构还原（分式、上下标、根式、矩阵、希腊字母、括号层级）、变量表（符号、单位、取值范围、首次定义位置与出处）、推导分步说明（假设/近似/边界条件/跨公式依赖）、数值核验（代入复算、数量级与单位一致性）。关键结果全部回到原文证据。

**何时使用**：科研公式的 LaTeX 还原、变量解释、推导核对、代入复算、符号一致性检查与知识结构化。
**不适用**：与公式无关的泛化问答；对公式"科学含义"的深度外推（本 Skill 只做结构识别、证据对齐与数值复算，含义推断须回到原文，不作常识脑补）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`（本案例任务说明）；科研材料也在 `/input/` 下，可能在子目录（如 `artifacts/`）。
- 先扫描 `/input` 发现文件，**不假设固定文件名或键名**：PDF 按魔数 `%PDF-` 识别，XML 按 `<?xml`/`<` 开头识别，图片按 PNG/JPEG 魔数识别。
- 本题结构事实来源：`artifacts/source-formulas.xml`（MathML 公式子集，保留分式、上下标与来源 ID）与 `artifacts/publisher-source.xml`（原始出版商 XML，用于符号定义检索）。**没有 MathML 公式表示时（如 C02），结构推导与复算不得反推。**
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：此时缺省契约字段为 `answer`；所有未知键不删除、不改名、缺值给 `null`/`[]`。
- 脚本一律用相对路径调用：`python3 -B scripts/main.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约
必须产出 `/app/output/result.json`，顶层至少包含：
- `case_id`（字符串）、`status`（`ok | partial | insufficient_evidence | input_error` 之一，诚实标注）；
- `case.json` 的 `output_contract` **全部字段**（原样键名回填到顶层，缺值 `null`/`[]`，未知字段保留）；
- `formulas`（公式 IR 数组）、`variables`（符号表）、`verification`（数值核验记录）；
- `sources`：数组，每项含 `locator`（如 `source-formulas.xml#e3` 或 `p3.col2.b12`）与 `quote`（逐字原文片段/确定性还原的 LaTeX），可加 `page`/`type`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`、`errors`、`degradations`、`limitations`、`runtime`、`change_log`（按时间记录每次落盘与改动）。

除 result.json 外可产出 `formulas.json`（公式 IR）、`symbols.json`（符号表）、`publisher_text.txt`（正文纯文本，供定义检索）、`report.md`（人类可读摘要）等可编辑产物；`result.json` 为硬性必需。**关键结论、数值、图元必须能回到材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。**

## 4. 核心方法：Formula IR 中间表示（与参考包的结构差异）
本包不以"版面阅读顺序"为主线，而以**公式结构为事实**，采用统一中间表示 Formula IR：每个公式节点含 `source_id`、`locator`、`latex`（确定性还原）、`symbols[]`（符号+结构角色 role：base/subscript/superscript/numerator/denominator/root-index）、`structure`（结构计数）、`brace_problems`、`dependencies[]`（跨公式引用）。下游的变量表、推导、数值核验、证据溯源全部消费该 IR，而不是原始文本，保证**同一输入重复运行结果一致**（确定性，无随机成分）。

符号三态 provenance（直接对应"讲得清"）：`defined_in_text`（原文有定义）/ `inferred_from_context`（上下文推断，须标注推断依据）/ `common_knowledge`（常识补充，须与原文区分）；未解决标 `unresolved`。**禁止把常识猜测伪装成原文定义。**

## 5. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `python3 -B scripts/main.py --skeleton-only` 写 `/app/output/result.json` 骨架 |
| 1 结构提取 | 3–10 min | ≤24 | case.json + XML | 完整跑 `scripts/main.py`：Formula IR、`formulas.json`、`symbols.json`、`publisher_text.txt` |
| 2 填字段与证据 | 10–14.5 min | ≤34 | IR + publisher_text.txt | 逐字段填 output_contract、变量定义、推导步骤、数值核验、`report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | `python3 -B scripts/main.py --verify` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别材料与公式源；缺 case.json → `insufficient_evidence`，坏 JSON → `input_error`，脚本仍写合法骨架。
- 阶段 1：运行完整 `main.py`，从 `source-formulas.xml` 提取 MathML → Formula IR → LaTeX；用 `publisher-source.xml` 生成正文纯文本供符号定义检索。校验顺序固定为**结构校验（括号/大括号配平、无丢项）→ 符号完整性（每个符号有 provenance）→ 数值复算 → 证据溯源**。
- 阶段 2：按 output_contract 逐字段填值；每个符号回填 `definition`/`unit`/`value_range`/`definition_locator` + 逐字 quote；推导步骤标明假设、近似、边界条件与依赖公式 ID。数值核验用 `formulas.eval_math(expr, values)` 与 `latex_to_infix_basic()`，代入结果与原文比对，数量级或单位不符记 `numeric_mismatch`。
- 阶段 3：`--verify` 退出码非 0 时修复后重跑；每次落盘前更新 `change_log`。

## 6. 自检清单（逐条可勾选，对应评分维度）
- [ ] result.json 存在且合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用性）。
- [ ] 结构还原：分式、上下标、根式、矩阵、希腊字母、括号层级一一对应，括号/大括号配平（认得准）。
- [ ] 符号表：每个符号有 token、结构角色、provenance、单位、取值范围、首次定义位置与逐字 quote（讲得清）。
- [ ] 推导步骤：可逐条检查，标明假设/近似/边界条件与跨公式依赖 ID（推得顺）。
- [ ] 数值核验：可计算公式代入复算，记录中间值与成立范围，符号/单位/数量级错误被标注（算得回）。
- [ ] 每条结论都有 locator + 逐字 quote；冲突来源都记录并标 `source_conflict`（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；无 MathML 公式表示时结构推导/复算写 `partial` 或 `insufficient_evidence`，不反推、不把未知填 0（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/main.py --help`、`scripts/formulas.py --help`、`scripts/selftest.py` 与 `--verify` 各跑一遍，退出码 0（运行稳定性）。

## 7. 降级策略
- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造公式、符号与数值。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录 `limitations`。
- 无 MathML 公式表示（C02 分支）：可核对明确指标与条件，但结构推导/复算写 `partial` 或 `insufficient_evidence`，**不得反推公式、不得把未知填 0**。
- 命名实体/乱码：未知 XML 实体保留为可见文本并记入 `unresolved_entities`，不猜测补齐；扫描件无文字层标 `scanned`，公式图像标 `image_formula` 并交人工接管。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 8. 最小调用示例（示例，非正式案例）
```bash
# 阶段 0：先落盘骨架
python3 -B scripts/main.py --input /input --output /app/output --work /app/work --skeleton-only
# 阶段 1：完整结构提取
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
# 阶段 3：自检
python3 -B scripts/main.py --verify --output /app/output
```
示意输出（标注为示例）：`result.json` 的 `status=partial`、`formulas[0].latex="E=\\frac{1}{2}mv^{2}"`、`variables[]` 含 provenance 字段——不冒充正式案例结果。
