# 公式约定与数据结构规范

本文件是 `SKILL.md` 第 3、5 节的细则，Agent 填写 result.json 时按此规范执行。所有"语义"字段由 Agent 结合原文证据填写，脚本只负责机械转换与复算。

## 1. 公式表示（认得准）

### 1.1 权威来源优先级
1. `artifacts/source-formulas.xml` 中的 MathML 节点（最高优先级，保留分式/上下标/来源 ID）。
2. `artifacts/publisher-source.xml` 中的 MathML 节点（全量副本，公式节点可能更多）。
3. PDF 文字层中可逐字提取的行间公式（标 `source=pdf_text`，`low_confidence`）。
4. 图像型公式：标 `source=image`，进入 `pending_human`，**不**用像素反推 LaTeX。

### 1.2 LaTeX 还原保真要求
- 分式 `mfrac` → `\frac{分子}{分母}`；上下标 `msup/msub/msubsup` → `{底}^{上}`、`{底}_{下}`、`{底}_{下}^{上}`。
- 根号 `msqrt/mroot` → `\sqrt{...}`、`\sqrt[次数]{...}`。
- 括号层级 `mfenced/mo` → `\left( \right)` 等，不塌缩层级。
- 希腊字母、运算符按 `core_impl.py` 的 `UNICODE_TO_LATEX` 映射；`mathvariant` 属性决定 upright/bold/blackboard，无属性时不加猜测（数学模式默认斜体）。
- 多字符标识符用 `\mathrm{...}` 包裹避免连乘误读；已知函数名（sin、cos、log、exp、lim…）转 `\sin` 等运算符形式。
- 单位保留原样（如 `cm^{-3}`、`Pa`），不换算、不翻译，避免引入数值错误。

### 1.3 转换结果的证据
每个公式条目：`{source_id, latex, mathml, variables, source}`；`source_id` 优先取 MathML 的 `id/data-id/source-id/rid`，缺失时给 `null` 并标 `low_confidence`。

## 2. 变量表（讲得清）

每项 schema：

```json
{
  "symbol": "σ_{ij}",
  "latex": "\\sigma_{ij}",
  "definition": "stress tensor",
  "definition_tier": "source_defined",
  "unit": "Pa",
  "unit_tier": "context_inferred",
  "range": "i,j ∈ {1,2,3}",
  "first_defined_at": {"locator": "p3.col1.b12", "quote": "σ denotes the stress tensor"},
  "inference_basis": null
}
```

### 2.1 证据层级（definition_tier / unit_tier / range 均需标注）
- `source_defined`：原文明确定义，必须有 `first_defined_at.locator + quote`。
- `context_inferred`：由上下文推断（如单位来自相邻句、范围来自求和下标），必须写 `inference_basis` 与不确定点。
- `common_knowledge`：标准记号（如 π、e、i 为虚数单位），明确标注"常识补充，非原文陈述"，不得冒充原文事实。
- `not_reported`：未找到，写入 `uncertainty.not_reported`，不编造定义。

### 2.2 禁止项
- 不按常识补全单位/范围后当作原文定义。
- 不把两个不同来源的符号定义静默合并；冲突时两项都记录并标 `source_conflict`。
- 符号同名不同义（如两个 `a` 在不同章节）分别建条目，不覆盖。

## 3. 推导步骤（推得顺）

每步 schema：

```json
{
  "step": "1",
  "from_formula": "eq3",
  "to_formula": "eq4",
  "description": "substitute eq2 into eq3",
  "assumption": "steady state, ∂/∂t = 0",
  "approximation": "first-order Taylor expansion",
  "boundary_condition": "f(0)=0",
  "evidence": {"locator": "p5.col2.b7", "quote": "neglecting transient terms gives"},
  "confidence": "high"
}
```

要求：
- 每步标明使用了哪个假设/近似/边界条件，读者能判断"这一步为什么成立"。
- 跨公式引用写 `from_formula/to_formula` 的 source_id，形成依赖链。
- 无法判断成立性的步骤写 `confidence=low` 并列入 `uncertainty.low_confidence`。

## 4. 数值核验（算得回）

### 4.1 流程
1. Agent 判断公式可计算，把 LaTeX 忠实翻译成纯算术表达式 `expression`（禁止 Python 函数调用、属性访问）。
2. 记录 `substitutions`（变量名 → 数值）与 `expected_value`（原文给出的结果值，可选）。
3. 运行 `python3 -B scripts/main.py recompute --output /app/output/result.json`，脚本用安全求值器复算并写回。

每项 schema：

```json
{
  "formula_id": "eq7",
  "expression": "sigma / (E * 1e-3)",
  "substitutions": {"sigma": 250.0, "E": 200000.0},
  "expected_value": 1.25,
  "expected_source": {"locator": "p8.col1.b3", "quote": "yields 1.25"},
  "computed": 1.25,
  "abs_error": 0.0,
  "match": true,
  "note": "单位已换算为一致的 SI 单位"
}
```

### 4.2 安全求值器限制（core_impl.safe_eval_numeric）
- 仅允许：数字、变量名、`+ - * / ** // %`、括号、单目正负。
- 禁止：属性访问、下标、函数调用、`__` 名称、任意语句。
- 除零、未定义变量、非数值常量均返回错误，不静默给 0。

### 4.3 无解/不成立的处理
- 代入无解、除零、单位不匹配、数量级明显不符：写入 `verification` 条目并标 `match=false` 或 `error`，同时列入 `uncertainty.unverifiable` 或 `low_confidence`，说明原因。
- 缺可复算原始数据（如 C02）：`status` 降级，**不**把未知量填 0 来"凑"结果。

## 5. 证据溯源（locator + quote）

- `locator` 格式：`p<页码>.col<栏号>.b<块序号>`（正文块）或公式 `source_id`（MathML 公式）。
- `quote` 必须是原文逐字片段（保留原文拼写/符号/标点），不得改写、不得意译。
- 一个结论对应一条 `sources` 条目；一条证据可支撑多个结论，但每条结论必须能定位。
- 冲突：同一指标两个来源不一致时，两项都记录并标 `source_conflict`，在 `uncertainty.conflicts` 说明冲突点与处理方式。

## 6. 元数据提取

`publisher-source.xml` 仅作定位辅助，提取 title / journal / doi / authors 并写入 `main_outputs.metadata`；识别不到给 `null`，不猜测补齐。这些元数据**不作为**科学结论的支撑证据。
