# 公式解析证据核对表（对应四层能力与评分维度）

每个 contract 字段的答案都必须是**四元组**：`value`（结果）+ `status`（四态）+ `evidence`（locator+quote 列表）+ `confidence`（可选）。只写"首行公式"或"一段 LaTeX"视为不完整。

## 1. 字段状态四态

| status | 含义 | 何时使用 |
|---|---|---|
| `reported` | 有原文依据的结论 | 已回填 locator+quote |
| `not_reported` | 原文未给出 | 不得编造；写入 `uncertainty.not_reported` |
| `source_conflict` | 两处来源不一致 | 两条都记，不静默择一 |
| `extraction_failed` | 材料存在但读不出 | 注明原因与人工接管位置 |

## 2. 四层逐项核对

**认得准（识别）**
- [ ] 每个公式有 `source_id` 定位与 `latex_issues`（brace 平衡等静态检查为空或已说明）
- [ ] 上下标、分式、根式、括号层级、希腊字母、单位与原文一一对应
- [ ] 多栏/编号/来源 ID 未串行；`formulas.tex` 可由 latex-compiler 编译

**讲得清（变量表）**
- [ ] 每个 `<mi>` 标识符进变量表，列 `symbol/definition/units/value_range/first_formula`
- [ ] 定义分级：`原文定义` / `上下文推断` / `常识补充`，后两档必须显式标记且不能当原文事实
- [ ] 单位与取值范围来自原文；缺失写 `not_reported`，不按常识补

**推得顺（推导）**
- [ ] 关键推导拆成可检查步骤，每步给：前提假设、近似、边界条件、引用的式号
- [ ] 跨公式依赖显式列出（如 `式(3)→式(5)` 用了 `式(2)` 的假设）
- [ ] 无法判定的一步标 `pending_human`，不跳步、不写"显然"

**算得回（数值复算）**
- [ ] 可计算表达式用 `mathml2latex.safe_arith` 复算，记录代入值与中间结果
- [ ] 符号/单位/数量级不一致写入 `uncertainty.conflicts` 与核验结论
- [ ] 无原始数据/公式缺失分支：输出 `partial`/`insufficient_evidence`，**不反推、不把未知填 0**

## 3. 证据条目最小示例（示意，非正式案例结果）

```json
{
  "locator": "source-formulas.xml#eq-3",
  "type": "mathml",
  "quote": "<math ...><mfrac><mi>a</mi><mi>b</mi></mfrac></math>",
  "latex": "\\frac{a}{b}",
  "identifiers": ["a", "b"]
}
```

正文类证据：

```json
{
  "locator": "publisher-source.xml#sec2.3",
  "type": "text",
  "quote": "where a is the acceleration in m/s^2",
  "page": null
}
```

## 4. 冲突与不确定

- 冲突：`uncertainty.conflicts` 记 `{"item": "...", "loc_a": "...", "quote_a": "...", "loc_b": "...", "quote_b": "..."}`。
- 低置信（OCR/模糊/乱码）：记 `uncertainty.low_confidence` 并标 `source=ocr` / `garbled_font`。
- 缺对象：记 `uncertainty.not_reported` 并写 `pending_human` 说明可人工接管位置。

## 5. 交付前自检命令

```bash
python3 -B scripts/selftest.py
python3 -B scripts/main.py verify --input /input --output /app/output --work /app/work
```

`verify` 退出码 0 才允许交付；非 0 先修复再重跑。注意：`selftest.py` 只对合成 MathML 做自检，不包含、也不伪造任何评测分数或正式案例答案。
