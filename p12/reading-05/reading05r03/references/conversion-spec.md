# 公式转换与结构契约说明

本文档描述 `scripts/main.py` 的 MathML→LaTeX 转换规则、`structure.json` 的字段契约，以及特征标志如何支撑「认得准 / 讲得清 / 推得顺 / 算得回」的自检。本文档是 SKILL.md 的方法说明，供他人复用与复核。

## 1. 支持的 MathML 元素与 LaTeX 映射

| MathML | LaTeX | 说明 |
|---|---|---|
| `<math display="block">` | `\[ … \]` | 行间公式；`display="inline"`/缺省为 `$ … $` |
| `<mrow>` | 子项拼接 | 仅在分式/根式/上下标等单参上下文用 `{}` 收拢 |
| `<mfrac>` | `\frac{num}{den}` | 触发 `has_fraction` |
| `<msqrt>` | `\sqrt{…}` | 触发 `has_root` |
| `<mroot>` | `\sqrt[index]{…}` | 索引在前，底数在后 |
| `<msup>` | `base^{sup}` | 触发 `has_script` |
| `<msub>` | `base_{sub}` | 触发 `has_script` |
| `<msubsup>` / `<mmultiscripts>` | `base_{sub}^{sup}` | 触发 `has_script` |
| `<mfenced open close>` | `\left<open> … \right<close>` | `{`/`}` 转义为 `\{`/`\}` |
| `<mtable>/<mtr>/<mtd>` | `\begin{matrix} … \end{matrix}` | `&` 分隔、`\\` 换行，触发 `has_matrix` |
| `<mover>` | `\vec/\bar/\hat/\tilde/\dot` 或 `\overset{above}{base}` | 触发 `has_accent` |
| `<munder>` | `\underset{below}{base}`；大运算符退化为 `\sum_{below}` | |
| `<munderover>` | `\underset{below}{\overset{above}{base}}`；大运算符 `\sum_{below}^{above}` | |
| `<mphantom>` | `\phantom{…}` | 保留空位 |
| `<mspace>` | `\;` | 空格 |
| `<menclose>/<mpadded>/<mstyle>/<merror>/<semantics>` | 递归子项 | 透传 |
| `<mi>` | 单字符按符号表，多字符函数名映射，其余 `\mathrm{…}` | 同时收录进符号清单 |
| `<mn>` | 原样 | 同时收录进数值清单 |
| `<mo>` | 运算符/希腊/关系符映射，危险字符转义 | |
| `<mtext>` | `\text{…}` | |
| `<annotation encoding*tex*>` | 直接取内嵌 TeX 文本 | 优先采用出版商原注 |

转换是**确定性**的：无随机成分、无外部依赖，同一 XML 两次运行输出一致。转换结果只是结构转写的基线，最终答案里的 LaTeX 由 Agent 依据原文逐字核对后定稿。

## 2. 符号映射约定

- 希腊字母：`α→\alpha`、`β→\beta`、`γ→\gamma`、`Δ→\Delta`、`Σ→\Sigma`、`Ω→\Omega` 等；变体 `ϵ→\varepsilon`、`ϕ→\varphi`、`ϑ→\vartheta`。
- 特殊常量：`ℏ→\hbar`、`ℓ→\ell`。
- 大运算符：`∑→\sum`、`∏→\prod`、`∫→\int`、`∬→\iint`、`∭→\iiint`。
- 微积分：`∂→\partial`、`∇→\nabla`。
- 关系/逻辑：`≤→\le`、`≥→\ge`、`≠→\ne`、`≈→\approx`、`∈→\in`、`→→\to`、`⇒→\Rightarrow`、`∀→\forall`、`∃→\exists`、`∧→\land`、`∨→\lor`、`¬→\neg`。
- 二元运算：`×→\times`、`÷→\div`、`·→\cdot`、`∘→\circ`、`±→\pm`、`∓→\mp`。
- 其它：`∞→\infty`、`∅→\emptyset`、`…→\ldots`、`⋯→\cdots`、`′→'`、`″→''`、`‖→\Vert`、`⊥→\perp`、`∠→\angle`、`⟨/⟩→\langle/\rangle`。
- 函数名：`sin/cos/tan/log/ln/exp/min/max/lim/sup/inf/det/gcd/mod/arg/dim/deg` 映射为带反斜杠的命令形式。
- 危险字符：`{ } & % # _ $` 一律转义，避免生成的 LaTeX 非法。

若符号不在映射表内，转换器原样保留字符，不猜测、不替换；Agent 需在变量表里标注「原文定义 / 上下文推断 / 常识补充」三态并给出定义位置。

## 3. structure.json 契约

```json
{
  "schema_version": "1.0.0",
  "has_formula_representation": true,
  "formula_count": 4,
  "formulas": [
    {
      "formula_id": "eq1",
      "source": "artifacts/source-formulas.xml",
      "line": 5,
      "locator": "artifacts/source-formulas.xml:L5",
      "latex": "\\[E=mc^{2}\\]",
      "mathml": "<math …>…</math>",
      "features": {
        "has_fraction": false,
        "has_script": true,
        "has_root": false,
        "has_accent": false,
        "has_matrix": false,
        "has_fence": false,
        "has_display": true,
        "max_depth": 4,
        "brace_balance": 0
      },
      "symbols": ["E", "c", "m"],
      "numbers": ["2"]
    }
  ],
  "symbols": [
    {"symbol": "c", "occurrences": [{"formula_id": "eq1", "locator": "…:L5"}]}
  ],
  "text_files": [{"relpath": "notes.md", "chars": 42}]
}
```

字段含义：

- `formula_id`：优先取 `<math>` 或其子节点的 `id`/`xml:id`；无 id 用稳定序号 `F-0001`（排序遍历保证稳定）。
- `line` / `locator`：定位优先按 id 属性字面量、次按整体序列化、最后按 `<math` 起始；找不到为 0。
- `features.max_depth`：MathML 树最大嵌套深度，用于评估公式复杂度。
- `features.brace_balance`：生成 LaTeX 中 `{` 与 `}` 的差，非 0 即提示转写可能丢括号/多括号，Agent 必须人工复核。
- `symbols`：公式中所有 `<mi>` 标识符（排序去重）；`numbers`：所有 `<mn>` 数值字面量。
- 顶层 `symbols`：跨公式汇总的符号出现位置索引，供「讲得清」逐符号回原文定位。

## 4. 特征标志 → 自检映射

| 特征 | 对应「认得准」检查点 |
|---|---|
| `has_fraction` | 分式分子分母是否对齐、无误合并 |
| `has_script` | 上下标是否正确附着、无错位 |
| `has_root` | 根号/根指数是否完整 |
| `has_accent` | 向量/平均值等重音是否正确 |
| `has_matrix` | 矩阵行列归属是否清晰 |
| `has_fence` | 括号层级与配对是否正确 |
| `brace_balance ≠ 0` | 立即人工复核，禁止直接定稿 |
| `max_depth` 异常高 | 检查嵌套是否过度压平或过度包裹 |

这些特征由脚本确定性计算，可与 Agent 手写 LaTeX 交叉核对：若 Agent 手写结果缺失 `has_fraction` 等结构，说明可能漏项，应回到原文复核。这是本 Skill 相对「直接贴 LaTeX」的实质改进之一。

## 5. 与固定案例的对应

- **C01、C03（含 `artifacts/publisher-source.xml` 与 `artifacts/source-formulas.xml`）**：`main.py` 解析 MathML 分式、上下标与来源 ID，产出结构清单；Agent 据此填变量表、推导步骤与数值核验。
- **C02（无公式表示、无逐条预测、无可复算原始数据）**：`main.py` 发现无 `<math>`，`has_formula_representation=false`，`status` 降级为 `partial`；Agent 只核对明确指标与条件，缺失对象的推导/复算如实标 `partial` 或 `insufficient_evidence`，**不反推公式、不把未知填 0**。

## 6. 确定性契约

- 输入发现按 `relpath` 排序；JSON 写盘 `sort_keys=True`、`ensure_ascii=False`、LF 换行。
- `result.json` 不含墙钟时间；`change_log` 用 `seq` 严格递增。
- `runtime.content_hash` 为「relpath + 文件 SHA256」的排序摘要；`selftest.py` 重算比对，不一致判失败。
- 写盘先写 `*.tmp` 再 `os.replace` 原子替换，中途异常不留空/半成品。
- 同一输入、任意顺序运行 bootstrap/main，最终 `result.json` 与 `structure.json` 字节级一致（已在本地以同一输入两次运行验证）。
