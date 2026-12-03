---
name: sci-math-reasoning
description: 科研公式解析与数学推理 Skill：把论文 MathML 公式转成结构保真的 LaTeX、变量定义表、推导依赖与数值代入核验，每条结论带 locator+逐字 quote 的可复核证据。当需要解析、解释、推导或复核论文公式并回到原文证据时使用。
version: 1.0.0
---

# sci-math-reasoning：公式解析与数学推理

## 1. 角色与何时使用

本 Skill 把真实论文公式解析为可复核的结构化结果，聚焦四个问题：**认得准**（公式结构与符号完整、无歧义还原，上下标/括号层级/希腊字母/单位不错位、不合并、不丢项）、**讲得清**（每个符号有可指回原文的定义、取值范围与单位，而不是按常识猜测）、**推得顺**（关键推导拆成可检查步骤，标明假设、近似与边界条件）、**算得回**（可计算公式代入数值复算，发现符号/单位/数量级错误）。

适用：公式识别与转 LaTeX、变量解释、推导说明、数值核验、结果复核与复用等科研阅读任务。公式表示来自输入 XML 的 MathML 节点；图像型公式由 Agent 调用 Harness 的 ocr-tool，结果标 `source=ocr`。

不适用：无需回到原文证据的纯符号演算；PDF 多栏版面还原（那是另一个 Skill 的职责）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料在 `/input/` 下，可能在子目录 `artifacts/`。
- 关键材料：`artifacts/publisher-source.xml`（原始出版商 XML，含公式上下文与变量定义）、`artifacts/source-formulas.xml`（公式节点派生子集，保留 MathML 分式、上下标与来源 ID）。C02 是真实缺失分支：没有公式表示、逐条预测或可复算原始数据。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名；XML 按 `<?xml`/`<` 识别，PDF 按 `%PDF-`，图片按 PNG/JPEG 魔数识别。
- `case.json` 可能缺 `output_contract`：缺省字段为 `answer`；所有未知键不改名、不删除。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- 脚本一律相对路径调用：`python3 -B scripts/main.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`（字符串）；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- `case.json` 的 `output_contract` **全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
- `sources`：数组，每项含 `locator`（如 `artifacts/source-formulas.xml::math[eq7]`）与 `quote`（逐字原文，MathML 或文本片段），可加 `type`/`page`；
- `evidence_map`：细粒度证据映射，含 `formulas` / `variables` / `derivations` / `verifications` 四层；
- `uncertainty`：`{not_reported, conflicts, low_confidence}` 三个数组；
- `pending_human`、`change_log`、`errors`、`degradations`、`limitations`、`runtime`、`artifacts`。

除 result.json 外可产出 `formulas.md`（公式目录 + LaTeX + 逐字 MathML）、`variables.md`（变量表）、`report.md`（人类可读摘要）等可编辑产物；`result.json` 为硬性必需。关键结论、数值、图元必须能回到材料逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架（status=partial），之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 动作与输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | 运行 `scripts/main.py` 写 result.json 骨架 + 契约字段空值 |
| 1 提取 | 3–10 min | ≤24 | XML + 骨架 | MathML→LaTeX、公式目录、符号提取、`formulas.md` 初稿 |
| 2 溯源与核验 | 10–13.5 min | ≤34 | 初稿 + task.md | 变量定义定位、推导依赖、数值核验、evidence_map、`report.md` |
| 3 定稿 | 13.5–15 min | — | result.json | `scripts/selftest.py` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别 XML/PDF/图片；运行 `python3 -B scripts/main.py`；case.json 缺失或坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：脚本优先解析 `source-formulas.xml`（公式目录），`publisher-source.xml` 建原文索引；每个公式转 LaTeX 并保留逐字 MathML 作为 quote。
- 阶段 2：对每个符号在 publisher 文本中定位定义（三态：`original_definition` / `context_inference` / `not_found`）；对可计算公式把绑定写入 `/app/work/bindings.json`（见下）重跑脚本做数值核验；共享符号生成推导依赖，假设/近似由 Agent 从原文补标。
- 阶段 3：`python3 -B scripts/main.py --help` 与 `python3 -B scripts/selftest.py` 各跑一遍退出码 0；用 `--patch patch.json` 合并人工精修字段。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性布局，无随机成分）。

数值核验绑定文件 `/app/work/bindings.json` 格式：
`{"verifications":[{"formula_id":"eq7","bindings":{"k":2.0,"x":3.0},"expected":9.0,"tolerance":1e-6}]}`；脚本按公式 `python_expr` 安全求值，返回 `computed`/`expected`/`abs_error`/`rel_error`/`within_tolerance`/`status`。

## 5. 证据溯源规范（本版重点）

- 每条结论三件套：`locator`（文件 + 节点/字符偏移）+ 逐字 `quote` + `evidence_status`；契约字段的每一项都回填到 `evidence_map`。
- `evidence_map.formulas`：公式 → `latex` / `python_expr` / `evaluable` / `symbols` / `quote` / `locator`。
- `evidence_map.variables`：符号 → 定义候选列表 + `definition_status`；定义三态：`original_definition`（原文明确 is/denotes/where/定义为）、`context_inference`（上下文推断）、`not_found`。常识补充必须标 `common_knowledge` 并列入 `low_confidence`。
- `evidence_map.derivations`：共享符号的跨公式依赖 + 假设/近似/边界条件（缺则 `assumption=null`，列入 `pending_human`）。
- `evidence_map.verifications`：代入绑定 + 中间值 + 容差 + 成立范围。
- 冲突不隐藏：同一指标来源不一致时两个都记录并标 `source_conflict`；未报告写 `not_reported`，不编造。

## 6. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON，含 case_id、status、全部契约字段、sources、evidence_map、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 公式 LaTeX 与原文符号、上下标、括号层级、希腊字母、单位一一对应，不合并不丢项（认得准 / 提得全）。
- [ ] 每个符号有定义定位 + 逐字 quote，区分原文定义/上下文推断/常识补充（讲得清 / 拆得清）。
- [ ] 推导依赖标出共享符号与假设、近似、边界条件（推得顺）。
- [ ] 可计算公式数值代入复算，中间值与容差记录，符号/单位/数量级错误可被发现（算得回）。
- [ ] 每条结论都有 locator + 逐字 quote，evidence_map 覆盖所有契约字段（可核验性 / 证据溯源）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 缺公式表示（C02 分支）→ `insufficient_evidence` + limitations，不反推公式、未知不填 0（诚实性）。
- [ ] 空输入、坏 JSON、缺输入、缺软件四种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `main.py --help`、`selftest.py` 各跑一遍退出码 0，重复运行结果一致（运行稳定性）。

## 7. 降级策略

- 无公式表示（C02 缺失分支）：`status=insufficient_evidence`，`limitations` 说明，只核对明确指标与条件，不做推导/复算，不反推公式，未知不填 0。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >8MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型公式、乱码字体：分别标 `limitations`（`encrypted` / `scanned` / `image_formula` / `garbled_font`）与人工接管位置，不猜测补齐。
- 符号歧义、单位缺失、代入无解：分别记 `low_confidence` / `not_reported` / `evaluation_failed`。
- 缺软件（OCR、LaTeX 编译不可用）：标 `missing_software`，用 XML MathML 可用部分，降级 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。
