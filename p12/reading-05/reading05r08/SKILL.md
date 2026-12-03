---
name: sci-formula-math
description: 科研公式解析与数学推理 Skill：把 publisher XML/MathML 与 PDF 片段中的公式还原为可核验的 LaTeX 与结构化表达，生成带证据定位的变量表、推导前提与数值核验结论，并诚实区分原文定义/上下文推断/常识补充。当需要解析论文公式并回答“认得准、讲得清、推得顺、算得回”的阅读题时使用。
version: 1.0.0
---

# sci-formula-math：科研公式解析与数学推理

## 1. 角色与何时使用
本 Skill 把科研材料中的公式还原成“可复核、可复算”的结构化结果：LaTeX 结构保真（上下标、括号层级、希腊字母、单位）、变量表（符号 → 原文定义/取值范围/单位/首次定义位置）、推导步骤（假设、近似、边界条件、跨公式依赖）、数值代入核验（符号/单位/数量级错误发现）。适用于阅读题中的公式转写、变量解释、推导说明、数值复算与核验任务。

不适用：与原文证据无关的泛化问答；需理解公式科学含义作创新性推理（本题只做结构识别、溯源与可复算核验，不编造推导）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`（本次案例任务说明）；科研材料（PDF、图片、XML、文本）也在 `/input/` 下，可能在子目录（如 `artifacts/`）。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名；PDF 按魔数 `%PDF-` 识别，XML 按 `<` 开头且含 `math`/`MathML` 标记识别，图片按 PNG/JPEG 魔数识别。
- **权威公式结构源**：`artifacts/source-formulas.xml`（实际公式节点的 MathML 派生子集）与 `artifacts/publisher-source.xml`（原始出版商 XML）。两者均只作输入结构，**不是线性化答案、不是推导**。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。case.json 缺 output_contract 时缺省契约字段为 `["answer"]`；所有未知键不删除、不改名、不回填假值。
- 脚本一律相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。相对路径以 Skill 安装根目录（`/skills/weekly-skill`）为基准；若运行时 cwd 不同，先定位到该目录再调用，或改用 `/skills/weekly-skill/scripts/...` 绝对路径。

## 3. 输出契约
- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`：字符串；
  - `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
  - `sources`：数组，每项含 `locator`（如 `formula-3/mfrac[1]/msup[1]` 或 `p3.col2.b12`）与 `quote`（逐字原文或原样 MathML 片段），可加 `page`/`type`；
  - `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
  - `pending_human`：数组，列出需人工接管项；`errors`/`degradations`：数组，记录异常与降级；
  - `change_log`：数组，按时间记录每次落盘与改动。
- 除 result.json 外可产出 `structure.json`（公式→LaTeX 与结构树）、`symbols.json`（变量表）、`verification.json`（数值核验记录）、`report.md`（人类可读摘要）、`full_text.md`（按阅读顺序正文）等可编辑产物；`result.json` 为硬性必需。
- 关键结论、数值、符号定义必须能回到材料中的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | 运行 `scripts/bootstrap.py` 写 `/app/output/result.json` 骨架 + `/app/work/manifest.json` |
| 1 结构提取 | 3–12 min | ≤24 | XML + PDF + 骨架 | `scripts/formulas.py parse-xml` 生成 `structure.json`、`symbols.json`；PDF 文本提取与公式定位 |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 output_contract、变量表三分类、推导步骤、数值核验、evidence map、`report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | 运行 `scripts/selftest.py` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别 XML/PDF/图片材料，运行 `scripts/bootstrap.py`；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：优先解析 `source-formulas.xml`/`publisher-source.xml` 的 MathML 节点（mfrac/msub/msup/msubsup/msqrt/mroot/mtable/mfenced/mo 等）→ LaTeX；PDF 用 Harness 的 pdf-text-tool 提取文本，公式行定位到页码/区块；扫描件用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：按 output_contract 逐字段填值；每个符号定义区分 **原文定义 / 上下文推断 / 常识补充** 三类并写进 `source` 字段；每条结论回填 locator+quote；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- 阶段 3：`python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性解析，无随机成分）。

## 5. 评分维度 → 流程 → 自检映射（本版设计核心）
每一分项都必须落到可执行步骤与可勾选自检项，逐条对齐平台评分维度。

| 评分维度 | 分值 | 本 Skill 对应流程 | 对应自检项 |
|---|---|---|---|
| 实际效果·任务完成度 | 15 | 阶段 1-2 产出 LaTeX + 变量表 + 推导说明，不只贴一段 LaTeX | 自检 2、3、5 |
| 实际效果·结果正确性 | 15 | MathML→LaTeX 结构保真 + 符号/单位/括号一一对应 | 自检 3、4、7 |
| 实际效果·结果完整性 | 5 | 覆盖变量表、推导步骤、边界条件、核验结论 | 自检 5、6 |
| 实际效果·结果可核验性 | 5 | locator+quote 溯源；数值复跑路径记录 | 自检 6、8 |
| 使用增益·质量/效率/可验证 | 25 | 同输入两次运行一致；脚本一次生成全部中间产物，减少手工比对 | 自检 10、11、12 |
| 创新增益 | 15 | MathML 保真还原 + 三分类变量表 + 符号一致性 + 安全数值核验 | 自检 4、7、9 |
| 可靠体验·调用/稳定/异常 | 10 | `--help` 退出 0；空输入/坏 JSON/缺软件降级；确定性 | 自检 1、10、13 |
| 生态贡献 | 10 | 文档、约定、词表、模板、核验脚本可复用 | 自检 14 |

## 6. 自检清单（逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、change_log、pending_human（调用与易用）。
- [ ] 每个公式都产出 LaTeX，且附结构树或可校验的等价表达（认得准）。
- [ ] 上下标、括号层级、希腊字母、单位不错位、不合并、不丢项（认得准）。
- [ ] 每个符号有可指回原文的定义、取值范围与单位，并标注来源类型（原文/推断/常识）（讲得清）。
- [ ] 推导拆成可检查步骤，标明假设、近似与边界条件（推得顺）。
- [ ] 跨公式引用的符号依赖关系已记录（推得顺）。
- [ ] 可计算公式给出代入值、中间值与成立范围，符号/单位/数量级错误被检出（算得回）。
- [ ] 每条关键结论都有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入、无公式表示（C02 分支）四种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `scripts/bootstrap.py --help`、`formulas.py --help`、`selftest.py --help` 与 selftest 各跑一遍退出码 0（运行稳定性）。
- [ ] C01/C03 用 source-formulas.xml 作权威结构；C02 缺失分支不反推公式、不把未知填 0（分支正确性）。
- [ ] 参考 references/ 的符号约定与评分映射已遵守（生态贡献）。

## 7. 降级策略
- 缺 XML/PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造公式、变量与数值。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型公式、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_formula`、`garbled_font`）与人工接管位置，不猜测补齐。
- **C02 缺失分支**：无公式表示/无逐条预测/无可复算原始数据时，只核对明确指标与条件；需缺失对象的推导/复算报 `partial` 或 `insufficient_evidence`，**严禁反推公式、严禁把未知填 0**。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 8. 关键规则（不可违反）
1. 公式目录（source-formulas.xml）是输入结构而非答案；不得直接当推导或线性化结果交付。
2. 符号定义三分类必须显式标注：原文明确定义、上下文推断、常识补充；不把常识猜测写成原文事实。
3. 数值代入须记录表达式、变量取值、中间值与来源；发现错误不改结论，标 `source_conflict` 或 `verification_failed`。
4. 不虚构 DOI、引用、数值、运行记录；未取得的信息写 `not_reported` 或进 `pending_human`。

## 9. 最小调用示例（示意，非正式案例）
以下为接口调用示意；`scheme` 内容为演示用合成片段，正式运行只以 `/input` 实际材料为准。

```bash
# 阶段 0：落盘骨架（前 3 分钟内）
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
# 阶段 1：解析权威 MathML → structure.json + symbols.json
python3 -B scripts/formulas.py parse-xml --xml /input/artifacts/source-formulas.xml --out /app/work
# 阶段 2：数值核验（示例：a=1,b=-3,c=2 代入二次求根，期望 2.0）
python3 -B scripts/formulas.py check \
  --expr "(-b + sqrt(b**2 - 4*a*c))/(2*a)" \
  --values '{"a":1,"b":-3,"c":2}' --expected 2.0
# 阶段 3：自检
python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json
```

示意输出（`check`）：`{"computed": 2.0, "expected": 2.0, "relative_error": 0.0, "sign_mismatch": false, "order_of_magnitude_error": false, "ok": true}`——仅为示例，不代表任何正式案例结果。
