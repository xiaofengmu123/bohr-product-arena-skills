---
name: sci-formula-reasoning
description: 科研公式解析与数学推理 Skill：从出版社 XML/MathML 或 PDF 提取公式并转 LaTeX，构建带原文定义的变量表，拆解推导步骤并数值核验，产出逐字段对齐 output_contract、带 locator+quote 证据与 change_log 的 result.json。用于需要"认得准、讲得清、推得顺、算得回"的科研公式阅读题。
version: 1.0.0
---

# sci-formula-reasoning：科研公式解析与数学推理

## 1. 角色与何时使用
本 Skill 把一个科研案例中的公式处理为可复核的结构化结果，覆盖四个能力：
- 认得准：把 XML 里的 MathML `math` / `tex-math` 节点确定性转成 LaTeX，完整保留分式、上下标、括号层级、希腊字母与单位，不合并、不丢项、不错位。
- 讲得清：为每个符号建立变量表，逐符号给出原文定义、取值范围与单位，并区分「原文定义 / 上下文推断 / 常识补充」三种来源。
- 推得顺：把关键推导拆成可检查的步骤，每步标明所用假设、近似、边界条件与跨公式依赖。
- 算得回：对可计算结论代入数值复算，记录中间值，检查符号、单位与数量级错误。

适用于阅读题中的公式转 LaTeX、变量解释、推导说明、数值核验与知识结构化。不适用：与公式无关的泛化问答；不需要回到原文证据的闲聊。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`；材料在 `/input/` 下，可能在子目录。
- 先扫描 `/input`，不假设固定文件名。优先识别三类对象：`case.json`（JSON 文本）、XML/HTML（含 MathML `math` 或 `tex-math` 节点，常见 `source-formulas.xml`、`publisher-source.xml`）、PDF（魔数 `%PDF-`）；图片按 PNG/JPEG 魔数识别。
- 工作目录 `/app/work`；最终产物写 `/app/output/`，硬性必需 `/app/output/result.json`。
- 脚本用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。
- 缺省时 `--input/--output/--work` 分别指向 `/input`、`/app/output`、`/app/work`。
- case.json 可能缺 output_contract：缺省契约字段为 `answer`；存在时**全部键原样回填，不改名、不删未知键**，缺值给 `null`/`[]`。

## 3. 输出契约（result.json）
顶层至少包含：
- `case_id`：字符串，与 case.json 一致；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- output_contract 的**全部字段**：逐字段对齐，键名原样；列表型给 `[]`，标量型给值，未报告给 `null` 且同步写入 `uncertainty.not_reported`；
- `sources`：数组，每项至少含 `locator`（如 `source-formulas.xml#eq-12` 或 `p3.col2`）与 `quote`（逐字原文/MathML 片段），可加 `page`/`type`/`status`（`source_conflict` 等）；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：数组，列出需人工接管的点；
- `change_log`：数组，按时间记录每次落盘与改动（每项含 `time` 与 `action`）；
- 可加 `errors` / `degradations` / `limitations` / `runtime`（保留诊断信息）。

规则：每个数值、每个符号定义、每一步推导、每次代入都要能回到材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进，任何阶段都不留空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | 运行 `bootstrap.py` 写 result.json 骨架 + manifest.json |
| 1 公式提取 | 3–12 min | ≤24 | XML/PDF + 骨架 | `formula.py extract` 产出 structure.json / formulas.md / full_text.md；PDF 用 pdf-text-tool + 必要时 OCR |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 output_contract、变量表、推导步骤、数值核验、evidence map、report.md |
| 3 定稿 | 14.5–15 min | — | result.json | `verify.py` 自检并修正，最后落盘 |

阶段说明：
- 阶段 0：读 case.json 与 task.md；坏 JSON 或缺 case.json 时 `bootstrap.py` 自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：XML 用 `python3 -B scripts/formula.py extract --input /input --output /app/output --work /app/work` 直接还原 MathML→LaTeX 与符号候选；PDF 用 pdf-text-tool 取文本与坐标，扫描件用 pdf-render-tool + ocr-tool，结果标 `source=ocr`；写好的 LaTeX 用 latex-compiler 编译校验（编译不过即视作未还原，回退重读原文）。
- 阶段 2：按 output_contract 逐字段填值；每条结论回填 locator+quote；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`；注意区分「有 XML 公式表示」与「无公式表示」的真实缺失分支（见降级策略）。
- 阶段 3：`python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json`；退出码非 0 时修复后重跑。
- 每次落盘前追加 `change_log`；重复运行结果一致（确定性，无随机）。

## 5. 自检清单（交付前逐条勾选，对应评分维度）
- [ ] result.json 存在且为合法 JSON，含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] output_contract 逐字段对齐：键名原样、无漏键、无改名，`verify.py` 退出码 0（输出契约完整）。
- [ ] 公式结构还原完整：分式/上下标/括号层级/希腊字母/单位不错位、不合并、不丢项（认得准）。
- [ ] 变量表逐符号有原文定义、取值范围、单位，并标「原文定义/上下文推断/常识补充」（讲得清）。
- [ ] 推导分步可检查，每步标假设/近似/边界条件与跨公式依赖（推得顺）。
- [ ] 可计算结论有数值代入、中间值与成立范围，符号/单位/数量级错误被识别（算得回）。
- [ ] 每个数值、定义、步骤、代入都能指回 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果；四个脚本 `--help` 与 `selftest.py` 端到端自检退出码 0（异常处理/运行稳定性）。

## 6. 降级策略
- 缺材料或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造公式、符号定义与数值。
- **无公式表示分支**（无 MathML/tex-math、无可复算原始数据）：凡涉及公式推导/数值复算的字段一律标 `partial`/`insufficient_evidence` 并写清原因；可核对的明确指标与条件仍可正常报告；**不得反推公式、不得把未知量填 0**。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >8MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型公式、乱码字体：分别标 `limitations`（`encrypted` / `scanned` / `image_formula` / `garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 latex-compiler/OCR 不可用）：标 `missing_software`，改用已有文本部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。

## 7. 脚本与资源
- `scripts/bootstrap.py`：输入发现 + result.json 骨架 + manifest.json。
- `scripts/formula.py`：MathML→LaTeX 转换、符号提取、结构输出、LaTeX lint（子命令 `extract` / `convert` / `vars` / `lint`）。
- `scripts/verify.py`：契约校验（字段对齐、sources/uncertainty/change_log 形状）。
- `scripts/selftest.py`：交付前自检（--help、端到端、空输入/坏 JSON 降级）。
- `references/contract.md`：输出契约与证据规范；`references/checklist.md`：逐条自检清单。
