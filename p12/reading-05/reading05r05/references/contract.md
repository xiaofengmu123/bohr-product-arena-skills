# 输出契约与证据规范

## 1. result.json 顶层结构

```json
{
  "case_id": "字符串，与 case.json 一致",
  "status": "ok | partial | insufficient_evidence | input_error",
  "<output_contract 的每个键>": "逐字段对齐：标量给值、列表给 []、未报告给 null",
  "sources": [],
  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
  "pending_human": [],
  "change_log": [{"time": "…", "action": "…"}],
  "errors": [],
  "degradations": [],
  "limitations": [],
  "runtime": {}
}
```

- 契约键必须**原样回填、不改名、不删除未知键**；缺 output_contract 时缺省契约字段为 `answer`。
- 元字段（sources / uncertainty / pending_human / change_log）为硬性必需；errors / degradations / limitations / runtime 用于诊断，可留空数组/对象。

## 2. 字段四态（每个契约字段都必须落入其一）

| 状态 | 写法 | 何时用 |
|---|---|---|
| reported | 字段给实际值 | 材料可证，且有 locator+quote |
| not_reported | 字段给 `null`，字段名加入 `uncertainty.not_reported` | 材料确实未报告 |
| source_conflict | 字段给冲突双方的值，来源各自入 `sources` 并标 `status:"source_conflict"`，字段名加入 `uncertainty.conflicts` | 同一指标两个来源不一致 |
| extraction_failed | 字段给 `null`，在 `degradations` 写 `{"field": …, "reason": …}`，字段名加入 `uncertainty.low_confidence` | 读取失败/公式截断/严重歧义 |

任何 null 字段都必须在 `not_reported`（或 degradations）中有说明，否则视为完整性缺口。

## 3. sources 证据条目

```json
{"locator": "source-formulas.xml#eq-12", "quote": "逐字原文/MathML 片段", "type": "mathml", "status": "source_conflict"}
```

- `locator` 可指回原文：XML 用 `文件名#source_id` 或 `文件名:元素路径`；PDF 用 `p页码.列.块`。
- `quote` 必须是材料中的**逐字片段**，不得改写、不得代拟；缺失时写 `not_reported`，不虚构。

## 4. change_log 规范

- 每次落盘前追加一条，含 `time`（ISO 时间）与 `action`（简短说明）。
- 阶段 0 的骨架写、阶段 1 的提取、阶段 2 的逐字段填值、阶段 3 的 verify 修正都要有对应记录。
- 重复运行应得到一致结果：脚本无随机成分；模型侧的判断如不确定要显式标 `low_confidence`。

## 5. 与评分维度的对应

- 认得准 → 公式 LaTeX 与 structure.json 的符号/括号/上下标还原。
- 讲得清 → 变量表：每符号「原文定义 / 上下文推断 / 常识补充」+ 范围 + 单位。
- 推得顺 → 推导步骤 + 假设/近似/边界条件 + 跨公式依赖。
- 算得回 → 数值代入 + 中间值 + 成立范围 + 符号/单位/数量级检查。
- 每条结论都能按 `sources` 的 locator+quote 复核（可核验性）。
