# 公式解析规则（formula-rules）

本文是 `scripts/formula_parse.py` 的规则说明，供 Agent 在阶段 1–2 填空时遵循；脚本负责确定性结构，Agent 负责语义回填与溯源。

## 1. 结构映射约定（MathML → LaTeX）
| MathML 节点 | LaTeX | 说明 |
|---|---|---|
| `msup` | `{base}^{exp}` | 上标，指数原样 |
| `msub` | `{base}_{sub}` | 下标 |
| `msubsup` | `{base}_{sub}^{sup}` | 同时上下标 |
| `mfrac` | `\frac{num}{den}` | `linethickness="0"` 时为 `\binom` |
| `msqrt` / `mroot` | `\sqrt{...}` / `\sqrt[i]{...}` | 根号与根指数 |
| `mover` | `\bar / \hat / \vec / \dot / \ddot / \tilde` | 重音算子；其余 `\overline` |
| `munderover` / `munder` / `mover` | 极限/求和形式 | 底标与顶标 |
| `mtable` | `\begin{matrix}` | 矩阵，行 `\\`、列 `&` |
| `mfenced` | `\left...\right` | 括号层级保留 |
| `mi` 单字符 | 斜体变量 | 希腊字母映射为 `\alpha` 等 |
| `mi` 多字符 | `\mathrm{...}` | 函数名 `sin/log/lim` 映射为 `\sin` 等 |
| `mtext` | `\text{...}` | 文本保真 |
| `semantics` | 取首个 presentation 子节点 | 忽略 `annotation` |

一致性校验：`mfrac` 必须恰好 2 个子节点、`msqrt` 恰好 1 个；结构树（`formula_model.json#formulas[].structure`）保留每个节点的 `tag/path/text/mathvariant`，供逐节点比对。

## 2. 符号溯源三态（symbol_table.provenance）
- `source`：**原文明确定义**。必须附 `definition/unit/range` 及 `locator + quote`（逐字原文）。例如「式中 $x$ 为…」。
- `context`：**上下文推断**（由临近文字、图题、同一符号的跨式使用推出）。必须附推断依据的 `quote`，且在 `note` 说明推断过程；不得升格为 `source`。
- `common`：**常识补充**（如 $\pi$、$e$、常见单位）。只在原文未定义且为通用常量/单位时使用，标记 `common`，不得伪装成原文。
- 原文未定义、又无法由上下文确定、且不属于常识的符号：写入 `uncertainty.not_reported`，`provenance` 置 `null`，禁止猜测。

每个符号至少包含：`symbol`（原字符）、`latex`、`role`（base/superscript/subscript/numerator/denominator/limit）、`definition`、`unit`、`range`、`first_locator`、`provenance`、`quote`。

## 3. 单位与取值范围
- 单位必须来自原文或可追溯的标准约定；单位缺失标 `missing_unit`，不得自行补齐数值。
- 取值范围区分「原文给定」与「由边界条件推导」；后者归入 `context`。
- 数值代入前统一检查量纲一致；量纲不一致标 `dimension_error`，不强行匹配。

## 4. 推导步骤（derivation_model）
每步至少含：`id`、`formula_refs`（引用的公式 source_id）、`step`（做了什么）、`assumption`（假设）、`approximation`（近似）、`boundary`（边界条件/成立范围）、`depends_on`（依赖的其它步骤或公式）。缺假设/边界时不得视为严格推导，标记 `partial`。

## 5. 数值核验（verification_model）
- 由 `formula_parse.py verify` 用白名单 AST 求值器实际计算，支持 `+ - * / // % **`、一元正负、`sqrt/log/exp/sin/cos/tan/…` 与 `pi/e/tau/inf`。
- 记录 `expression / values / units / expected / actual / abs_error / rel_error / match / error_type`。
- `error_type` 枚举：`mismatch`（不匹配）、`evaluation_error`（无法计算）、`no_expected`（无对照值）、`dimension_error`、`missing_unit`、`no_solution`。
- 匹配容差默认 `1e-9`，可在 spec 里覆盖；数量级错位（如 `1e3` 对 `1e-3`）必须显式报 `mismatch`。

## 6. 边界
- 本 Skill 覆盖行间公式、分式、上下标、矩阵/分段函数（mtable）、希腊字母、单位与数值核验；不覆盖需语义理解的「公式含义推理」。
- 公式目录（source-formulas.xml）是结构节点集合，**不是线性化答案或推导**；推导与答案必须由 Agent 依据原文另行给出并回填证据。
