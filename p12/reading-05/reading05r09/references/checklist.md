# 检查清单与符号约定

本文是 `SKILL.md` 第 5 节的补充：自检逐条说明、符号/证据约定、agent_fills.json 契约。运行脚本与格式必须与本文一致。

## 1. 自检逐条说明

| # | 检查项 | 通过标准 | 失败时处理 |
|---|---|---|---|
| 1 | 结构完整 | result.json 合法，含 case_id/status/契约字段/sources/uncertainty/pending_human/change_log | 重跑 main.py |
| 2 | 公式保真 | LaTeX 与原文符号、上下标、括号、希腊字母、单位一一对应 | 校对 MathML 节点，修正转换 |
| 3 | 符号可溯源 | 每个变量有 locator+quote，kind 区分 definition/contextual/common | 回原文定位，写入 agent_fills |
| 4 | 推导可检查 | 每步有假设/近似/边界/引用 | 补全推导数组 |
| 5 | 数值可复算 | 代入给出 computed/expected/relative_error，mismatch 给数量级提示 | 修正 expression 或 units |
| 6 | 可核验 | 关键结论均有 locator+quote，冲突标 source_conflict | 补 sources |
| 7 | 四态齐全 | reported/not_reported/source_conflict/extraction_failed 都覆盖 | 补 uncertainty |
| 8 | 诚实 | 缺数据不编造，C02 分支如实 partial/insufficient_evidence | 改 status+limitations |
| 9 | 异常处理 | 空输入/坏 JSON/坏 XML/缺输入均落合法 JSON | 跑 selftest |
| 10 | 稳定 | `scripts/selftest.py` 退出码 0；main.py --help 与 verify 退出码 0 | 修复后重跑 |

## 2. 符号与证据约定

- `locator`：能回到原文的最小定位，形式如 `p3.col2.b12`、`(5)`、`fig2`、`eq:12` 或 `idx:7`（文档序）。
- `quote`：逐字原文片段，不转写、不改写；公式类 quote 可用还原后的 LaTeX。
- `kind`（变量）：`definition`（原文明确定义）/ `contextual`（上下文推断）/ `common`（常识补充）；后两者必须进 `uncertainty.low_confidence` 或 `not_reported`。
- 冲突：同一符号两处定义不一致时，两处都记入 `sources` 并在 `uncertainty.conflicts` 标 `source_conflict`，不静默择一。
- 单位：能确定则填 `unit`，不能确定写 `null` 并进 `not_reported`，**不填 0、不猜 SI 换算**。

## 3. agent_fills.json 契约（阶段 2 由 Agent 写，脚本合并）

```json
{
  "answer": null,
  "variables": [{"symbol": "E", "latex": "E", "name": "总动能", "unit": "J",
                 "range": "E>=0", "definition": "总动能", "kind": "definition",
                 "evidence": "where E is the total kinetic energy", "locator": "p2.col1"}],
  "derivation": [{"step": 1, "from": "eq1", "to": "eq2", "assumption": "无外力",
                  "boundary": "v(0)=0", "latex": "..."}],
  "checks": [{"formula_id": "eq1", "expression": "0.5*m*v^2",
              "values": {"m": 2.0, "v": 3.0}, "expected": 9.0, "tolerance": 1e-6}],
  "sources": [{"locator": "p2.col1", "quote": "...", "type": "text"}],
  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
  "pending_human": []
}
```

脚本会把这些内容深合并进 result.json（Agent 覆盖脚本启发式结果）；未提供的字段保持脚本默认或 `null`。

## 4. 无公式表示分支（C02 类真实缺失）

- 输入中无 XML/无 tex-math/无 math 节点时，脚本产出 `status=insufficient_evidence`、`formulas=[]`，并把缺口写入 `uncertainty.not_reported` 与 `pending_human`。
- 若材料中仍有可核对的明确指标或条件，Agent 填 `verification`/`variables` 后，status 可升为 `partial`。
- **禁止**反推公式、禁止把未知数值填 0、禁止声称完整复现原研究。
