# 公式解析约定与符号约束

本文件说明 `scripts/formulas.py` 采用的确定性规则，供 Agent 在阶段 2 填字段、阶段 3 自检时对照。任何与原文不一致之处以原文为准，并在 `uncertainty.conflicts` 中记录，不静默择一。

## 1. MathML → LaTeX 映射（确定性、可复跑）

| MathML 节点 | LaTeX 输出 | 备注 |
|---|---|---|
| `mfrac` | `\frac{num}{den}` | 分子分母按子节点顺序 |
| `msup` / `msub` / `msubsup` | `b^{s}` / `b_{s}` / `b_{s}^{s}` | 保留上下标归属 |
| `msqrt` / `mroot` | `\sqrt{x}` / `\sqrt[n]{x}` | 根指数单独标注 |
| `mover` / `munder` | `\overline/\vec/\hat/\tilde` 或 `\overset/\underset` | 按重音内容选择 |
| `mfenced` | `\left( ... \right)` | 尊重 open/close/separators 属性 |
| `mtable/mtr/mtd` | `\begin{matrix}...\end{matrix}` | 单元格以 `&` 分隔 |
| `<mi>` 单字符 | 原文（希腊字母转 `\alpha` 等） | 保持斜体变量 |
| `<mi>` 多字符 | 已知算子 `\sin`/`\log`…，否则 `\mathit{...}` | 区分函数名与变量名 |
| `<mn>` | 数字原样 | 不猜测单位 |
| `<mo>` | Unicode → `\times`/`\leq`/`\sum`… | 见 `MO_MAP` 映射表 |

## 2. 命名实体与未知字符

- 文件级先替换 MathML/ISO 命名实体（`&alpha;` → `α`，`&le;` → `≤`）；标准实体 `amp/lt/gt/quot/apos` 留给 XML 解析器。
- 未收录实体保留为可见文本并记入 `unresolved_entities`，**不猜测补齐**。
- 乱码、扫描件、公式图像分别标 `garbled_font` / `scanned` / `image_formula`，交人工接管位置。

## 3. 符号 provenance 三态（对应"讲得清"）

| 取值 | 含义 | 必须附带 |
|---|---|---|
| `defined_in_text` | 原文有明确定义 | `definition` + `definition_locator` + 逐字 quote |
| `inferred_from_context` | 由上下文推断 | `definition` + 推断依据（引用原文条件） |
| `common_knowledge` | 常识补充 | 明确标注"非原文"，与原文定义区分 |
| `unresolved` | 无法定位 | 写入 `uncertainty.not_reported` |

每个符号尽量补齐：`token`、`role`（base/subscript/superscript/numerator/denominator/root-index）、`unit`、`value_range`、`definition_locator`。**单位与取值范围只能来自原文，缺则记 `not_reported`，不按常识填。**

## 4. 数值核验约定（对应"算得回"）

- 用 `formulas.eval_math(expr, variables)` 做白名单 AST 安全求值；`latex_to_infix_basic()` 只处理 `\frac`/`\sqrt`/`^{}`/`\times`/`\cdot`/`\mathrm` 等**已文档化的子集**，其余须人工改写为 infix，不静默转换。
- 每次核验记录：`expr`、`variables`（代入值及单位）、`value`、`expected`（原文值）、`status`（match / mismatch / cannot_check）。
- 数量级或单位不一致标 `numeric_mismatch` 并写入 `verification`，不自行"修正"原文。
- 无 MathML 公式或无可复算数据（C02 分支）：核验写 `cannot_check`，整体 `status` 为 `partial`/`insufficient_evidence`，**不得反推公式、不得把未知填 0**。

## 5. locator 与来源定位

- XML 公式：`source-formulas.xml#<source_id>`（结构事实），原始全文定位用 `publisher-source.xml#<id>` 或正文段落号。
- PDF 公式/表格：`p<页码>.col<列>.b<块号>`；图片型内容用图片路径 + 区域。
- 每个 `sources` 条目必须同时含 `locator` 与逐字 `quote`；同一指标多来源不一致时两个都记录并标 `source_conflict`。

## 6. 字段状态四态

`reported`（有原文证据）/ `not_reported`（材料未报告）/ `source_conflict`（多来源冲突）/ `extraction_failed`（能识别存在但无法可靠提取）。缺值统一给 `null`/`[]`，不改名、不删未知键。
