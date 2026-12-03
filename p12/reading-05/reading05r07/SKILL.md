---
name: sci-formula-math
description: 科研论文公式解析与可复核数学推理 Skill：MathML→LaTeX 保真还原、变量定义三级溯源（原文/推断/常识）、推导步骤拆解、数值代入核验与单位/数量级检查。当需要把论文公式转成可复核结构化结果并支持复算时使用。
version: 2.0.0
---

# sci-formula-math：公式解析与可复核数学推理

## 1. 角色与何时使用

本 Skill 把论文中的公式还原为可复核的结构化结果：`MathML→LaTeX` 保真转换（分式、上下标、括号层级、希腊字母、矩阵/分段函数）、变量定义三级溯源（原文定义 `explicit` / 上下文推断 `inferred` / 常识补充 `assumed`）、推导步骤拆解（假设/近似/边界条件）、数值代入核验（中间值、数量级与单位检查）。适用于科研阅读题中的公式解析、变量解释、推导说明、数值核验与结果复核。

不适用：与原文公式无关的泛化问答；要求理解公式物理/化学含义并给出超出材料证据的结论（此时只做结构还原与可核验部分，其余标 `not_reported` 或 `insufficient_evidence`）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json` 与 `/input/task.md`；科研材料（PDF、图片、文本、XML）也在 `/input/` 下，可能在子目录（如 `artifacts/publisher-source.xml`、`artifacts/source-formulas.xml`）。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名；XML 按 `<math>`/MathML 节点识别，PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG/GIF 魔数识别。
- `case.json` 可能缺 `output_contract`：此时缺省契约字段为 `answer`；未知键不删除、不改名。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- 脚本一律用相对路径调用：
  - `python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`
  - `python3 -B scripts/formulas.py --input /input --output /app/output --work /app/work [--definitions ...] [--substitutions ...] [--expected ...]`
  - `python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json`

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- `answer` 与 case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
- `parsed`：公式/变量/推导/核验结构化结果（`formulas`、`variables`、`derivation`、`verification`、`representation`）；
- `sources`：数组，每项含 `locator`（如 `source-formulas.xml#eq1`、`p3.col2.b12`）与 `quote`（逐字原文或还原的 LaTeX），可加 `type`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：需要人工接管的位置；
- `errors` / `degradations` / `limitations`：异常、降级与限制；
- `change_log`：数组，按时间记录每次落盘与改动。

除 `result.json` 外可产出 `full_formulas.md`（按阅读顺序的公式清单）、`report.md`（人类可读摘要）、`work/structure.json`（结构化草稿）。`result.json` 为硬性必需。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 `result.json` 骨架，之后只做增量改进；任何中途异常都不许留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | `/input` 全部文件 | 运行 `scripts/bootstrap.py` 写 `result.json` 骨架 + `work/manifest.json` |
| 1 提取与版式 | 3–12 min | ≤24 | XML/PDF + 骨架 | 运行 `scripts/formulas.py`：MathML→LaTeX、变量清单、数值核验初稿，产出 `full_formulas.md`、`work/structure.json` |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md + 原文 | 逐字段填 `output_contract`/变量定义/推导步骤/核验结论，回填 locator+quote |
| 3 定稿 | 14.5–15 min | — | result.json | 运行 `scripts/verify.py` 校验并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别材料，运行 `scripts/bootstrap.py`；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：优先解析 `artifacts/source-formulas.xml` 与 `publisher-source.xml` 的 MathML 节点（`mfrac`/`msub`/`msup`/`msubsup`/`mroot`/`mtable`/希腊字母/`mathvariant`），转成可校验 LaTeX 并生成变量清单（默认 `provenance=not_reported`）；无 XML 时扫描文本中的 `$$…$$` / `\(…\)` / `equation` 环境兜底；PDF 无文字层时用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：按 output_contract 逐字段填值；变量定义必须标注 `explicit`（需 locator+quote）/`inferred`/`assumed` 三级之一，`assumed` 的常识补充不得冒充原文定义；推导步骤写明假设、近似、边界条件；可复算公式用 `--substitutions`/`--expected` 代入核验。
- 阶段 3：`python3 -B scripts/verify.py` 退出码非 0 时修复后重跑；交付前跑 `--selftest`。
- 每次落盘前更新 `change_log`；布局确定性，无随机成分（时间戳仅用于日志）。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 公式 LaTeX 保真：上下标、括号层级、希腊字母、单位不错位、不合并、不丢项（认得准）。
- [ ] 变量表三级 provenance 齐全，`explicit` 定义均有 locator+quote，`assumed` 标注为常识补充（讲得清）。
- [ ] 推导步骤含所用假设、近似、边界条件，可判断每一步为何成立（推得顺）。
- [ ] 可计算公式已代入数值复算，记录中间值与成立范围，数量级/单位问题被标记（算得回）。
- [ ] 每个结论/数值/符号定义可指回原文逐字片段；冲突来源都记录并标 `source_conflict`（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件/缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺参数、超大文件四种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `scripts/bootstrap.py --help`、`scripts/formulas.py --help`、`scripts/verify.py --help` 与 `verify.py --selftest` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

- 缺 PDF/XML/材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造公式、变量定义与数值。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 无 MathML 表示（如 C02 真实缺失分支）：`parsed.representation=absent`，只核对材料中可得的明确指标与条件；涉及缺失公式的推导/复算标 `partial` 或 `insufficient_evidence`，不得反推公式或把未知填 0。
- 加密 PDF、无文字层扫描件、图片型公式、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_formula`、`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（OCR/LaTeX 编译器不可用）：标 `missing_software`，改用已可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 证据溯源规范

- 每个关键结论/数值/符号定义都要有 `locator` + 逐字 `quote`。locator 用 `source-formulas.xml#eq1`、`p3.col2.b12`、`paragraph L12` 等形式，规范化写入 `sources`。
- 冲突信息不隐藏：同一指标两个来源不一致时两者都记录并标 `source_conflict`。
- 不虚构引用、DOI、数值；缺失就写 `pending_human` 或 `not_reported`。
- `assumed` 记法提示（如 `π`、`α` 的常见含义）来自 `scripts/formulas.py` 内置 `COMMON_HINTS`，仅作核对提示，Agent 必须回到原文确认后才能升为 `explicit`。

## 8. 依赖、复用与维护

- 依赖：仅 Python 3 标准库（`xml.etree`、`json`、`argparse`、`ast`、`math`、`re`、`subprocess`），无第三方包。
- 脚本：`scripts/bootstrap.py`（发现输入 + 落盘骨架）、`scripts/formulas.py`（MathML→LaTeX + 变量清单 + 数值核验）、`scripts/verify.py`（契约校验 + `--selftest`）。
- 参考：`references/checklist.md`（逐条可勾选自检）、`references/mathml-latex-conventions.md`（转换规则与符号约定）。
- 变量定义/数值代入的输入格式见 `references/mathml-latex-conventions.md`；运行前先跑 `scripts/verify.py --selftest` 确认环境正常。
