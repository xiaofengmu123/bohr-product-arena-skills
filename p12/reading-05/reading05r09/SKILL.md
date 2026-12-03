---
name: formula-reading
description: 科研公式解析与数学推理 Skill：从论文 PDF / 出版商 XML（MathML、TeX）还原 LaTeX、建立变量表、拆解推导前提并做数值代入核验，逐条回到原文 locator+quote。当需要把科研材料中的公式转成可复核结构化结果（解析、翻译、问答、提取、核验、知识结构化）时使用。
version: 1.0.0
---

# formula-reading：科研公式解析与数学推理

## 1. 角色与何时使用

本 Skill 把科研材料中的公式还原为**可复核、可复算**的结构化结果，围绕四个目标：

| 目标 | 含义 | 对应手段 |
|---|---|---|
| 认得准 | 结构/符号/上下标/括号/希腊字母/单位不错位、不合并、不丢项 | `scripts/formula_core.py` 的 MathML→LaTeX 转换（tex-math 优先） |
| 讲得清 | 每个符号指回原文定义、单位与取值范围，区分原文定义/推断/常识 | 变量表 + `paragraphs` 定位 + 逐字 quote |
| 推得顺 | 推导拆成可检查步骤，标假设、近似、边界与跨公式引用 | `derivation` 数组（Agent 回填，脚本校验） |
| 算得回 | 可计算式代入数值复算，发现符号/单位/数量级错误 | `formula_core.safe_eval` + `verification` 核验 |

**触发**：任务要求从 PDF/XML 还原公式、建立变量表、解释符号、拆解推导或代入数值核验；材料含 publisher-source.xml、source-formulas.xml、tex-math、mml:math 或公式图像。
**不触发**：与原文无关的泛化问答；需理解公式科学含义的深度推理（本题只还原结构与可机械核验的事实，不替代科学判断）。

## 2. 输入契约

- 运行时固定输入为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料（PDF、XML、图片、文本）也在 `/input/` 下，可能在子目录。
- **先扫描 `/input` 发现文件，不假设固定文件名或键名**；PDF 按魔数 `%PDF-`、图片按 PNG/JPEG 魔数、XML 按 `<?xml`/`<article`/`<math` 识别。
- 工作目录 `/app/work`（临时），最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本一律相对路径调用：`python3 -B scripts/main.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约

- 必须产出 `/app/output/result.json`，顶层至少包含：`case_id`（字符串）、`status`（`ok | partial | insufficient_evidence | input_error`）、case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）、主产物 `formulas` / `variables` / `derivation` / `verification` / `answer`，以及 `sources`、`uncertainty`（`not_reported` / `conflicts` / `low_confidence` 三数组）、`pending_human`、`errors`、`degradations`、`limitations`、`runtime`、`change_log`。
- 除 result.json 外，脚本自动产出可编辑的 `formulas.md`、`report.md`、`structure.json`（含公式、变量、段落定位与一致性报告）。
- 关键结论、数值、符号定义必须能回到材料的逐字片段（`locator` + `quote`）；冲突信息两项都记录并标 `source_conflict`，不静默择一。

### 3.1 方法要点（可重复性）

- **MathML→LaTeX 保真规则**：`mfrac`（分式）、`msup`/`msub`/`msubsup`（上下标）、`msqrt`/`mroot`（根式）、`mover`/`munder`/`munderover`（重音/极限）、`mfenced`（括号）、`mtable`（矩阵→`array`）、希腊字母、常见运算符映射（×→`\times`、≤→`\leq`、∂→`\partial` 等）；`semantics` 跳过 `annotation`；同一公式既有 `tex-math` 又有 `mml:math` 时**优先 tex-math**。
- **安全求值**：递归下降解析器，仅白名单函数（sin/cos/tan/exp/log/sqrt/abs/min/max/pow 等）与常量 pi/e，禁 `eval`/`exec`；`^` 右结合；未知变量报错而非静默。
- **数值核验**：代入给出 computed/expected/relative_error；`mismatch` 时给出数量级差，差 ≥1 个数量级提示"疑似单位或数量级错误"。
- **状态判定**：无输入文件→`insufficient_evidence`；case.json 坏/缺→`input_error`；无公式→`insufficient_evidence`；有公式但 Agent 未回填定义/推导/核验→`partial`；全部回填且无冲突→`ok`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json partial 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 动作 |
|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | 扫描 `/input`，读 case.json/task.md，运行 `scripts/main.py` 写 result.json 骨架 + 记录契约键 |
| 1 抽取 | 3–9 min | ≤24 | 脚本读 XML（publisher-source.xml 优先 tex-math，source-formulas.xml 转 MathML），抽取段落定位；PDF 用 pdf-text-tool 逐页取文本与坐标块，写入 `/app/work/pdf_blocks.jsonl` |
| 2 填字段 | 9–13.5 min | ≤34 | 逐符号回原文定位定义（locator+quote），写 `/app/work/agent_fills.json`；变量表、推导步骤、数值核验 spec、证据 quotes 全部进该文件 |
| 3 定稿 | 13.5–15 min | — | 重跑 `scripts/main.py` 合并 agent_fills；`python3 -B scripts/selftest.py` 与 verify，修复后落盘 |

- 阶段 0：case.json 缺失/坏 JSON 时脚本自动降级为 `input_error`，仍写合法骨架；不许留下空产物。
- 阶段 1：公式以 XML 中的 MathML/TeX 为准；无文字层扫描件用 pdf-render-tool + ocr-tool，结果标 `source=ocr`、`limitations=scanned`。
- 阶段 2：Agent 的变量定义/推导/核验全部通过 `agent_fills.json` 交给脚本合并，保证单一事实来源与可重复运行（格式见 `references/checklist.md`）。
- 阶段 3：`python3 -B scripts/main.py verify` 退出码非 0 时修复后重跑；每次落盘前更新 `change_log`；重复运行结果一致（无随机成分，时间戳仅为运行记录）。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且合法；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 公式还原保真：分式、上下标、括号层级、希腊字母、单位不错位、不合并、不丢项（认得准）。
- [ ] 每个符号定义回到原文，区分 原文定义 / 上下文推断 / 常识补充，不按常识猜测混入变量表（讲得清）。
- [ ] 关键推导拆成可检查步骤，标明假设、近似、边界条件与跨公式引用（推得顺）。
- [ ] 可计算式代入数值复算，给出中间值、相对误差与数量级检查；符号/单位/数量级错误被同一流程发现（算得回）。
- [ ] 每条结论有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；C02 类"无公式表示"分支如实报 partial / insufficient_evidence，不反推公式、不把未知填 0（诚实性）。
- [ ] 空输入、坏 JSON、坏 XML、缺输入各能降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/selftest.py` 退出码 0；`main.py --help`、`main.py verify` 各跑一遍（运行稳定性）。

## 6. 降级策略

- 缺 XML/无公式表示：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造公式与数值；可核对明确指标时降为 `partial`。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型公式、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_formula`、`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 `partial`。
- 数值代入无解、单位缺失、符号严重歧义：标 `not_reported` 或 `low_confidence`，写 `pending_human`，不填 0。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 参考文件与最小调用示例（示意，非正式案例）

- 符号/证据约定、agent_fills.json 契约、逐条自检说明：见 `references/checklist.md`。

```bash
# 全流程（确定性骨架 + 公式抽取 + 段落定位 + 契约回填）
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
# 自检（交付前必须通过）
python3 -B scripts/selftest.py
```

`result.json` 示意结构（标注为示例）：

```json
{
  "case_id": "example-001",
  "status": "partial",
  "formulas": [{"locator": "(1)", "source_id": "eq1", "latex": "E = \\frac{1}{2} m v^{2}", "kind": "tex-math"}],
  "variables": [{"symbol": "E", "unit": "J", "definition": "总动能", "kind": "definition", "locator": "p2.col1"}],
  "verification": [{"expression": "0.5*m*v^2", "values": {"m": 2, "v": 3}, "expected": 9, "status": "ok"}],
  "sources": [{"locator": "p2.col1", "quote": "where E is the total kinetic energy"}],
  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
  "change_log": [{"action": "bootstrap", "note": "落盘 partial 骨架"}]
}
```
