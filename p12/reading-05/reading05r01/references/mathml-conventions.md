# MathML 转换与证据溯源规范

本文件规定 `scripts/mathml.py` 与 `scripts/main.py` 的符号约定、locator 格式与证据粒度，供复核与二次开发。

## 1. MathML → LaTeX 转换规则

| MathML 元素 | LaTeX 输出 | 说明 |
|---|---|---|
| `<mi>` 单字符 | 直接符号（隐式斜体） | 希腊字母映射为 `\alpha` 等 |
| `<mi>` 多字符 | `\mathrm{...}`；已知函数名输出 `\sin` 等 | 避免误拼为乘积 |
| `<mn>` | 字面数字 | |
| `<mo>` | 运算符映射（`×`→`\times` 等） | 未知运算符退化为 `\text{...}` |
| `<mfrac>` | `\frac{num}{den}` | 分式保真 |
| `<msup>` / `<msub>` / `<msubsup>` | `{base}^{exp}` / `{base}_{sub}` / `{base}_{sub}^{sup}` | 上下标保真 |
| `<msqrt>` / `<mroot>` | `\sqrt{x}` / `\sqrt[i]{x}` | 根式保真 |
| `<mtable>`/`<mtr>`/`<mtd>` | `\begin{matrix} ... \end{matrix}` | 行列对齐 |
| `<mfenced>` | `\left( ... \right)` | 括号层级 |
| `<mover>`/`<munder>` | `\overline`/`\vec`/`\hat` 或 `\sum_{...}` | 极限/重音 |
| `<mtext>` | `\text{...}` | 单位与文字 |

约束：转换必须**结构保真**——不合并、不丢项、不错位；遇到未覆盖结构在 `limitations` 标注，不猜测补齐。

## 2. 符号约定

- 希腊字母 Unicode（`α β γ …`）→ LaTeX 命令（`\alpha \beta \gamma …`）与 ASCII 标识符（`alpha beta gamma …`），后者供数值核验用。
- 运算符统一到 LaTeX 命令（`×`→`\times`、`·`→`\cdot`、`÷`→`\div`、`≤`→`\leq` 等）。
- 单位保留在 `<mtext>` 中输出 `\text{...}`，不并入变量。
- 数学字母数字字符（斜体/粗体/手写体 Unicode）先经 NFKD 规范化为 ASCII 再输出。

## 3. 数值核验规则（算得回）

- `mathml_to_python` 仅对可分式、乘方、根式、四则运算的结构产出可求值表达式；下标、矩阵、累加、极限标记为 `evaluable=false`。
- 等式（含 `=`/`==`）拆分为左/右两侧：求值右侧，与 `expected` 或左侧绑定变量值比较。
- 求值用 AST 白名单（`sqrt sin cos tan log exp abs min max pow` 等），禁 eval/任意代码。
- 结果字段：`computed` / `expected` / `abs_error` / `rel_error` / `within_tolerance` / `status`（`matched`/`mismatch`/`evaluation_failed`/`not_evaluable`）。
- 单位/数量级错误通过 `rel_error` 与容差暴露；无解（除零、未定义变量）记 `evaluation_failed`，不填 0。

## 4. locator 格式

- 公式节点：`artifacts/source-formulas.xml::math[<id或序号>]`，优先用 `id` 属性。
- 原文定义：`artifacts/publisher-source.xml::text[<字符偏移>]`，quote 取该偏移前后各约 120/160 字符。
- 图片/OCR：`artifacts/<file>#<page>`，标 `source=ocr`。

locator 必须**稳定可复现**：同一输入两次运行 locator 相同（确定性）。

## 5. 证据粒度（evidence_map）

- `formulas`：每条公式 → `formula_id / locator / quote / latex / python_expr / evaluable / symbols / linked_source_id`。
- `variables`：每个符号 → `symbol / latex / ascii / occurrences / definition_candidates / definition / definition_status`。
- `derivations`：共享符号依赖 → `symbol / from / to / relation / assumption / evidence`（指向来源公式）。
- `verifications`：每条核验 → `formula_id / bindings / computed / expected / abs_error / rel_error / within_tolerance / status / evidence`。

## 6. 变量定义三态判定

- `original_definition`：上下文含 `is / denotes / represents / defined / where / with / := / 定义为 / 表示` 等定义标记。
- `context_inference`：符号出现于上下文但无明确定义句，属推断。
- `not_found`：全文未定位到符号；列入 `uncertainty.not_reported`。

常识补充（如 `g=9.8 m/s²`）必须显式标 `common_knowledge` 并列入 `uncertainty.low_confidence`，不得冒充原文定义。

## 7. 重复运行确定性

- 文件发现按相对路径排序；公式按 locator 去重排序；无随机数、无时间依赖（`change_log`/`runtime` 的时间戳除外）。
- `selftest.py` 的 determinism 用例比较去掉 `change_log`/`runtime` 后的结果必须完全一致。
