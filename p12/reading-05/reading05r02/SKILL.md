---
name: formula-mathml-reading
description: 科研文献公式解析与数学推理 Skill：把出版商 XML/MathML 确定性地转为可复核的 LaTeX（分式、上下标、根式、矩阵、希腊字母与单位不错位、不丢项），并围绕“认得准/讲得清/推得顺/算得回”四层产出变量表、推导步骤与数值复算，每条结论回指原文（locator+逐字 quote）。当案例提供 publisher-source.xml / source-formulas.xml（含 MathML 分式、上下标与来源 ID），或需对公式做识别、解释、推导、核验时使用。
version: 1.0.0
---

# formula-mathml-reading：公式解析与数学推理

## 1. 角色与何时使用

把一份科研材料的公式解析为**可复核的结构化结果**：MathML→LaTeX、变量表、推导前提与数值核验，所有结论可回到原文位置与逐字片段。适用：公式识别、变量解释、推导说明、数值核验、结果复用。不适用：无材料依据的泛化推理；本 Skill 按结构保真与证据溯源工作，科学含义由材料决定，不按常识补齐。

关键取舍（与 PDF 版式类 Skill 的差异）：**确定性优先**。MathML 转 LaTeX 由脚本完成、零模型请求消耗；模型请求只用于“符号定义、推导合理性、数值复算”等必须读原文理解的语义层。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料在 `/input/` 下，可能在 `artifacts/` 子目录。先扫描再假设，不认固定文件名。
- 材料按扩展名/魔数识别：`*.xml`（重点 `publisher-source.xml`、`source-formulas.xml`）、PDF（`%PDF-`）、PNG/JPEG、`*.tex`/`*.txt`/`*.md`。单文件 >2MB 跳过并记录。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- case.json 可能缺 `output_contract`：缺省契约字段为 `answer`；未知键不删除、不改名、不重写含义。
- 脚本一律相对路径调用：`python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层包含：

- `case_id`（字符串）；
- `status`：`ok | partial | insufficient_evidence | input_error`，诚实标注；
- case.json `output_contract` 的**全部字段**（原样键名；缺值给 `null`，未知字段保留；每个字段在 `fields` 中带 `value`、`status`、`evidence`）；
- `sources`：数组，每项 `locator`（如 `source-formulas.xml#eq-3`）+ `quote`（逐字原文，MathML 用原始 XML 片段）+ `latex`/`identifiers`/`type`/`page`；
- `uncertainty`：`not_reported` / `conflicts` / `low_confidence` 三数组；
- `pending_human`、`change_log`（按时间记录每次落盘）、`errors`、`degradations`、`runtime`（预算与耗时）。

除 result.json 外产出可编辑产物：`report.md`（人类可读摘要）、`formulas.tex`（可经 latex-compiler 编译）、`formulas.json`、`variables.json`。`result.json` 为硬性必需。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版合法的 partial result.json，之后只做增量改进，不重写确定性层。**

| 阶段 | 时间窗 | 请求预算 | 动作 |
|---|---|---|---|
| 0 骨架 | 0–1 min | 0 | `python3 -B scripts/main.py bootstrap ...`：发现材料、读 case/task、写 partial 骨架 + manifest |
| 1 确定性提取 | 1–3 min | 0 | bootstrap 内部已跑：XML→LaTeX 全量转换、写 formulas.tex/.json、variables.json、回填 `sources` |
| 2 语义补全 | 3–14 min | ≤58 | 按 task.md 与 output_contract 逐字段填：变量定义、推导步骤、数值复算、核验结论 |
| 3 定稿 | 14–15 min | ≤6 | `python3 -B scripts/main.py finalize ...`：补齐缺失字段、盖 runtime、自检并修正 |

- 阶段 1 是**零模型成本**的确定性产物：即使后续超时，`sources` 中的“认得准”层（LaTeX+来源 ID）已完整落盘。
- 阶段 2 只做语义增量：每条结论写入对应 contract 字段并回填 `locator + quote`；冲突标 `source_conflict`，未报告标 `not_reported`，读不出标 `extraction_failed`。
- 每次落盘前更新 `change_log`；同一输入重复运行结果一致（无随机成分）。

## 5. 四层能力与产法（对应评分维度）

1. **认得准**：跑 `scripts/mathml2latex.py`。分式→`\frac`、上下标→`{}_{}^{}`、根式→`\sqrt[n]{}`、矩阵→`matrix`、大运算符上下限、希腊字母（ε→`\varepsilon`、ϕ→`\phi`，按码点区分）、单位 `\text{}`；每个公式记录 `source_id` 与 `latex_issues`。
2. **讲得清**：由 `/input/artifacts/source-formulas.xml` 的 `<mi>` 标识符自动生成变量骨架（`variables.json`），再回 publisher-source.xml 找定义句，区分**原文定义 / 上下文推断 / 常识补充**三档，写明单位与取值范围；不做无来源猜测。
3. **推得顺**：把关键推导拆成可检查步骤，每步标注所用假设、近似、边界条件与跨公式依赖（引用式号）；无法判定的一步写 `pending_human`，不跳步。
4. **算得回**：对可计算表达式用 `mathml2latex.safe_arith` 做受限算术复算，记录中间值；发现符号/单位/数量级错误写入 `uncertainty.conflicts` 与核验结论；无原始数据时写 `not_reported`，**不得把未知量填 0 或反推公式**。

## 6. 自检清单（逐条勾选）

- [ ] result.json 合法 JSON，含 case_id、status、全部 contract 字段、sources、uncertainty、pending_human、change_log
- [ ] 每个公式的 LaTeX 与原文符号、上下标、括号层级、希腊字母、单位一一对应，不合并、不丢项
- [ ] 变量表每项可指回原文定义位置，并区分原文定义/推断/补充三档
- [ ] 推导步骤带假设、近似、边界条件与跨公式依赖
- [ ] 数值复算有中间值与成立范围，符号/单位/数量级错误被记录
- [ ] 每条结论有 locator+逐字 quote；冲突来源两项都记
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed
- [ ] 未报告不编造、缺软件缺数据写 limitations；不伪造运行记录
- [ ] 空输入、坏 JSON、缺 XML 三种情况各降级为合法结果
- [ ] 交付前跑 `python3 -B scripts/selftest.py`、`scripts/main.py --help`、`scripts/mathml2latex.py --help` 与 `verify`，退出码 0

## 7. 降级策略（如实标注，不编造）

- **缺 XML/MathML**（含 C02 缺失分支）：可核对明确指标与条件者正常核验；需缺失对象的推导/复算输出 `partial` 或 `insufficient_evidence`，`uncertainty.not_reported` 列出缺口，**不得反推公式或把未知填 0**。
- 坏 JSON/坏编码：捕获记入 `errors`/`degradations`，继续处理其余材料；case.json 缺失或坏 JSON 时降级为 `input_error` 仍写合法骨架。
- 无文字层扫描件/图片型公式：用 ocr-tool，结果标 `source=ocr` 并降为 `low_confidence`；MathML 乱码字体标 `garbled_font`。
- 缺软件（latex-compiler/ocr 不可用）：标 `missing_software`，保留 LaTeX 文本可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不允许空产物。

## 8. 证据溯源规则

- locator 形如 `source-formulas.xml#<source_id>` 或 `publisher-source.xml#<id>`；无 id 用 `math[N]`。
- quote 必须是逐字片段：MathML 用 `ET.tostring` 的原始 XML，正文用原文句；不得用改写句当 quote。
- 同一指标两处不一致时两条都记并标 `source_conflict`，不静默择一。
- `publisher-source.xml` 与 `source-formulas.xml` 同时存在时按 `source_id` 对齐同一公式，逐对核验派生子集是否忠实于原文（分式、上下标、来源 ID），不一致记 `source_conflict`。
- 不虚构引用、DOI、数值；缺失写 `pending_human`/`not_reported`。

## 9. 目录结构

```text
SKILL.md                 # 本文件：用途、契约、流程、自检、降级
scripts/
  mathml2latex.py        # 核心库：MathML→LaTeX、标识符/数字流、受限算术、静态检查
  main.py                # 编排：bootstrap/extract/finalize/verify（确定性落盘）
  selftest.py            # 合成 MathML 自检（非评测分数，退出码 0 为通过）
references/
  mathml-latex-mapping.md   # MathML 元素/符号→LaTeX 映射与已知歧义
  formula-evidence-checklist.md  # 四层能力逐项证据核对表
```
