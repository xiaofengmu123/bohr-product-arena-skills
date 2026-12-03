# MathML → LaTeX 映射规则（scripts/mathml2latex.py 的语义约定）

本文是 `scripts/mathml2latex.py` 的行为说明，供人工复核或扩展。核心原则：**保结构、不猜含义、逐码点映射**。脚本只按元素结构与 Unicode 码点做确定性转换，科学含义一律留给语义层（模型+原文）。

## 1. 元素映射

| MathML | LaTeX | 说明 |
|---|---|---|
| `<mi>x</mi>`（单拉丁字母） | `x` | 数学模式默认斜体 |
| `<mi>α</mi>` | `\alpha` | 按码点：ε(U+03B5)→`\varepsilon`，ϵ(U+03F5)→`\epsilon`；φ(U+03C6)→`\varphi`，ϕ(U+03D5)→`\phi` |
| `<mi>sin</mi>`（多字符） | `\sin` | 命名的函数名映射；未知多字符→`\mathrm{...}` |
| `<mn>3</mn>` | `3` | 十进制逗号保留原样，不重解释 |
| `<mo>≤</mo>` | `\leq` | 全量运算符/关系/集合/箭头映射见脚本 `OPERATOR_MAP` |
| `<mfrac><m:mi>a</m:mi><m:mi>b</m:mi></mfrac>` | `\frac{a}{b}` | `bevelled="true"`→`{a}/{b}` |
| `<msup>/<msub>/<msubsup>` | `{base}^{sup}` / `{base}_{sub}` / `{base}_{sub}^{sup}` | 一律加大括号分组，避免 `_xy` 歧义 |
| `<mroot> base index </mroot>` | `\sqrt[index]{base}` | 注意子元素顺序：第一个是底数，第二个是根指数 |
| `<msqrt>` | `\sqrt{...}` | |
| `<mfenced open close separators>` | `\left( ... \right)` | 分隔符逐项插入 |
| `<mtable><mtr><mtd>` | `\begin{matrix}...&...\\...\end{matrix}` | 需括号时由外层 `mfenced` 提供 |
| `<munderover><mo>∑</mo><mi>i</mi><mi>n</mi>` | `{\sum}_{i}^{n}` | 大运算符/`lim` 上下限用 `_{}^{}`，LaTeX 自动转极限 |
| `<mover>/<munder>` | 重音/`\vec`/`\overbrace`/`\underbrace` 或上下标 | 依 over/under 符号查表 |
| `<mtext>kg</mtext>` | `\text{kg}` | 文本转义 |
| `<mspace width="1em">` | `\quad`；0.5em→`\;`；0.27em→`\:`；否则 `\,` | |
| `<annotation>/<annotation-xml>` | 忽略 | 不做来源引用依据 |

## 2. 命名空间与来源 ID

- 按**局部名**匹配（`tag.rsplit("}",1)[-1]`），兼容 `m:`、`mml:`、`ns0:` 任意前缀与无前缀。
- `source_id` 取公式节点自身或**最近祖先**的 `id`/`label`/`source-id`/`data-source-id` 属性，生成 locator `文件#source_id`；无 id 用 `math[N]`。
- 对 JATS/PMC 的 `<disp-formula id="eq-7">`，id 会正确附着到其内 `<math>`。

## 3. 已知歧义（必须由语义层判定，脚本不代判）

1. **微分记号**：`<mi>d</mi><mi>v</mi>` 常表示 `dv`，脚本输出 `d v`（两个标识符）。若上下文为 `\frac{dv}{dt}`，语义层应识别 `d`/`∂` 为微分算子而非变量。
2. **不可见算符**：U+2061（不可见乘号）→`\,`，U+2062（函数应用）→空串；不得据此把相邻量判为相乘。
3. **`<mi>` 多字符**：`CO2`、`cm`、`Re` 会转 `\mathrm{...}`；是否为变量/单位/函数由原文定义决定。
4. **`<mtable>` 对齐**：脚本输出无对齐符的 `matrix`；若原文有 `columnalign` 语义，语义层再标注。
5. **`|` 竖线**：既可能是绝对值也可能是范数；脚本保留 `|`，语义层按上下文标 `\lvert/\rvert` 或 `\lVert/\rVert`。

## 4. 复用方式

```bash
python3 -B scripts/mathml2latex.py publisher-source.xml --json   # 全量公式清单
python3 -B scripts/main.py extract --input /input --output /app/output --work /app/work
python3 -B scripts/main.py verify --input /input --output /app/output --work /app/work
```

`formulas.json` 含 `latex`、`identifiers`、`numbers`、`latex_issues` 与 `raw_mathml`（截断至 4000 字符并标 `raw_mathml_truncated`），是变量表与符号一致性检查的输入。
