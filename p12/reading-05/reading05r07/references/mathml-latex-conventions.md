# MathML→LaTeX 规则、符号约定与核验格式

## 1. MathML→LaTeX 转换规则（`scripts/formulas.py` 内置，确定性、无随机）

| MathML 节点 | LaTeX 输出 |
|---|---|
| `mfrac` | `\frac{num}{den}` |
| `msqrt` / `mroot` | `\sqrt{...}` / `\sqrt[n]{...}` |
| `msub` / `msup` / `msubsup` | `{base}_{sub}` / `{base}^{sup}` / `{base}_{sub}^{sup}` |
| `munder` / `mover` / `munderover` | `\underset{..}{base}` / `\overset{..}{base}` / 组合 |
| `mtable`/`mtr`/`mtd` | `\begin{matrix}...\end{matrix}`；两列 left/right 对齐常见分段函数 → `cases` |
| `mfenced` | `\left<open> ... \right<close>` |
| `mi` 单字符 | 斜体变量；希腊字母→`\alpha` 等；`sin`/`log` 等→`\sin`/`\log` |
| `mi` 多字符 | `\mathrm{...}`，避免读成逐字符乘积 |
| `mo` | Unicode 运算符映射（`∑→\sum`、`∫→\int`、`≤→\leq`、`×→\times` 等） |
| `mathvariant` | `bold→\mathbf`、`double-struck→\mathbb`、`script→\mathcal` 等 |
| `mtext`/`ms` | `\text{...}`，内部转义特殊字符 |
| `annotation[xml]`（tex 编码） | 原样返回 LaTeX |

命名空间自动剥离（`{http://www.w3.org/1998/Math/MathML}math` 按局部名 `math` 识别），兼容 presentation 与 content MathML（`apply/ci/cn` 的子集）。

## 2. 变量定义三级溯源（provenance）

| 级别 | 含义 | 证据要求 |
|---|---|---|
| `explicit` | 原文明确给出的定义 | 必须有 `source_locator` + `quote`，否则脚本自动降级为 `inferred` |
| `inferred` | 由上下文推断 | 建议附 locator；无则说明推断依据 |
| `assumed` | 常识补充提示 | 必须标明是常识，不得冒充原文定义 |
| `not_reported` | 未报告/未找到 | 默认值；脚本不猜测 |

脚本自动提取符号清单时，`provenance` 默认 `not_reported`；若符号命中内置 `COMMON_HINTS`（如 `π`、`α`、`σ`），标记为 `assumed` 并附提示，Agent 必须回到原文确认后才能升为 `explicit`。

## 3. 变量定义输入格式（`--definitions`）

```json
{
  "α": {
    "definition": "原文中定义为……",
    "unit": "rad",
    "range": "[0, π]",
    "provenance": "explicit",
    "source_locator": "p3.col2.b12",
    "quote": "α is the ..."
  }
}
```

## 4. 数值核验（`--substitutions` / `--expected`）

```json
// substitutions.json：symbol -> 值（可带单位）
{"a": {"value": 6, "unit": "m"}, "b": {"value": 3, "unit": "s"}}
```

```json
// expected.json：formula_id -> 期望值
{"eq3": {"value": 1.5, "tolerance": 1e-6, "unit": "m/s"}}
```

- 脚本只对「纯数值 + 已绑定符号」的 MathML 公式做安全 AST 求值（禁止任意代码执行）。
- 输出 `value`（中间值）、`expected`、`match`、`residual`；数量级偏离 >1e6 或 <1e-6 时记 `magnitude_issue`，预期单位未出现在代入单位中时记入 `verification.unit_issues`。
- 含关系符（`=`、`<`）或未绑定符号的公式自动进入 `unchecked` 并说明原因，不伪造结果。

## 5. 单位约定

- 单位沿用原文记号（如 `rad`、`m/s`、`kg·m²/s²`），不做自动换算；换算需 Agent 说明换算系数并复核。
- 数值核验是字符串级单位一致性检查 + 数量级检查，属启发式，结论标注 `low_confidence` 供人工复核。

## 6. 证据定位（locator）

- MathML 公式：`source-formulas.xml#eq1` 或 `publisher-source.xml#<id>`。
- PDF 正文：`p<页>.col<栏>.b<块>`（如 `p3.col2.b12`）或 `p<页> L<行>`。
- 文本/表格：文件名 + 段落/行号。
