# 公式符号约定与规则（供 Agent 执行时查阅）

本文件定义本 Skill 的符号还原、变量表三分类、推导前提、数值核验与缺失分支规则。执行时以本文为准，不按常识猜符号含义。

## 1. MathML 元素覆盖与 LaTeX 映射

`scripts/formulas.py` 已实现以下元素的节点级还原，缺失项记录到 `uncertainty`，不静默丢弃：

| MathML | LaTeX | 说明 |
|---|---|---|
| `mi` | 单字符意大利体 / `\alpha` 等希腊字母 | 多字符名加 `\mathrm{}` |
| `mn` | 原样数字 | 保留原文数值，不改写 |
| `mo` | 运算符映射（`∑→\sum` 等） | 未知运算符保留原符号 |
| `mrow` / `mstyle` | 子节点拼接 | 分组不加括号 |
| `mfrac` | `\frac{num}{den}` | 分子分母分别用 `{}` 包裹 |
| `msup` / `msub` / `msubsup` | `base^{exp}` / `base_{sub}` / `base_{sub}^{exp}` | 三者不合并、不丢项 |
| `msqrt` / `mroot` | `\sqrt{...}` / `\sqrt[n]{...}` | 根指数放 `[]` |
| `mtable` / `mtr` / `mtd` | `\begin{array}{c...} ... \end{array}` | 列以 `&` 分隔、行以 `\\` 分隔 |
| `mfenced` | `\left( ... \right)` | open/close/separators 属性照读 |
| `munder` / `mover` / `munderover` | `base_{...}` / `base^{...}` / `base_{...}^{...}` | 大算子求和积分照此还原 |
| `mlabeledtr` | 内容列 | 首列公式编号单独记 `label` |
| `mathvariant` | `\mathbf`/`\boldsymbol`/`\mathrm`/`\mathbb` 等 | 用于区分标量/向量/集合 |

### 括号与层级规则

- 括号层级必须与原文一致，不得为“美观”合并或删除任何括号。
- 花括号 `{`、`}` 转义为 `\{`、`\}`，避免与 LaTeX 分组混淆。
- 每个公式跑 `check_latex_balance`，出现 `unbalanced_*` 必须回原文核对后修复。

## 2. 变量表三分类（硬规则）

每个符号的“定义”必须显式标注来源，只能取以下三类之一：

1. **原文定义（definition）**：原文明确写出“X 表示 / is defined as / let X be / where X is”等定义句。
2. **上下文推断（inferred）**：从前后公式、量纲或图表推断，但原文没有逐字定义。
3. **常识补充（convention）**：如 `π`、`e`、`g`（重力加速度）等通用常数或惯例符号，须在变量表中注明“常识补充”。

变量表每条记录至少含：`symbol`（字面符号）、`meaning`（含义）、`unit`（单位，缺则 `not_reported`）、`domain`（取值范围/边界，缺则 `not_reported`）、`source`（三类之一）、`locator`（原文定位）、`quote`（逐字原文）。不把常识猜测写成原文事实；不确定就写 `not_reported` 并进 `low_confidence`。

## 3. 推导前提（推得顺）

- 每步推导必须单独一条：`step`（步骤内容）、`basis`（依据：上一式编号/公理/定理/定义）、`assumption`（假设）、`approximation`（近似）、`boundary`（边界条件）。
- 跨公式引用的符号依赖写进 `depends_on`：列出本步骤引用的其他公式编号与符号。
- 无原文依据的步骤标 `inferred`，不得写成既定事实。

## 4. 数值核验（算得回）

- 只对原文给出可计算式与足够取值时做代入；缺值不补 0、不猜值。
- 调用 `formulas.py check`，输出 `computed`、`expected`、`absolute_error`、`relative_error`、`sign_mismatch`、`order_of_magnitude_error`。
- 出现 `sign_mismatch`（符号相反）或 `order_of_magnitude_error`（差 10 倍以上）时，标 `source_conflict` 或 `verification_failed`，不改结论。
- 代入无解（除零、未知符号）返回 `evaluate_failed`，写进 `uncertainty`，不伪造中间值。

## 5. 缺失分支规则（C01/C03/C02）

- **C01/C03**：`artifacts/source-formulas.xml` 与 `artifacts/publisher-source.xml` 是权威公式结构输入；`source-formulas.xml` 是实际公式节点的派生子集，**不是线性化答案、不是推导**。用它做结构还原与溯源，不用它当成品答案。
- **C02**：原始快照无公式表示、无逐条预测、无可复算原始数据。此时：
  - 可以核对明确写出的指标与条件；
  - 需要缺失对象的推导/复算必须报 `partial` 或 `insufficient_evidence`；
  - **严禁反推公式、严禁把未知填 0**；
  - 在 `uncertainty.not_reported` 中逐项列出缺口，进 `pending_human`。

## 6. 诚实性与确定性

- 不虚构 DOI、引用、数值、运行记录；未取得的信息写 `not_reported`。
- 同一输入两次运行必须产出相同结果：脚本无随机数、无时间依赖的排序差异（时间仅进 change_log 与 runtime，不影响结构字段）。
- 中途异常只在已落盘的骨架上增量标注，绝不留空产物。
