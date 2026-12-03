# 分析规则与评分维度映射

## 1. 评分维度 → result.json 字段

| 评分维度 | 分值 | result.json 对应字段 |
|---|---|---|
| 真实困难 | 15 | `research_problem.specific_difficulty`、`impact_on_research` |
| 开发理由 | 15 | `plugin_design.rationale`、`plugin_design.form` |
| 新增能力 | 15 | `capability.new_operations`、`plugin_design.workflow_steps` |
| 结果可靠 | 15 | `reliability`（evidence_map 引用、source_conflicts） |
| 实际使用 | 20 | `real_use.used_in_step`、`real_use.evidence_of_use` |
| 实际改善 | 20 | `real_use.improvement` |

每个字段的取值都必须能回到 `evidence_map.json` 的 `locator` + `quote`；回不到原材料的字段只能填 `not_reported` 或 `null`。

## 2. 证据强度规则

- 逐字引用的材料内容 → 事实（`表明`/`证实`）。
- 从材料推断、但材料未直接写出的结论 → 推断（标注 `uncertainty`）。
- 两个来源对同一指标给不同值时 → 都记录，并在 `reliability.source_conflicts` 中列出；不得只保留一个。
- 无法从材料获得的信息（DOI、数值、使用证据等）→ `not_reported`，绝不补造。

## 3. 候选冲突的判定

`evidence.py` 的同单位多值只是 `candidate_conflicts`（筛查提示），不等于真实冲突。判定为 `source_conflict` 前必须核对：

- 两个值是否针对同一对象、同一条件；
- 是否只是单位换算、口径不同或上下文不同。

不能确认时保留在 `candidate_conflicts`，并写入 `uncertainty`。

## 4. result.json 最小结构

```json
{
  "case_id": "...",
  "title": "...",
  "status": "partial",
  "research_problem": {"domain": null, "research_question": null, "specific_difficulty": null, "impact_on_research": null},
  "plugin_design": {"name": null, "form": "skill", "purpose": null, "rationale": null, "workflow_steps": [], "io_contract": {}, "deliverables": [], "generated_by": "scaffold", "note": null},
  "capability": {"new_operations": [], "verification_method": null},
  "reliability": {"evidence_map_ref": "evidence_map.json", "source_conflicts": [], "candidate_conflicts": [], "reproducibility": null},
  "real_use": {"used_in_step": "not_reported", "evidence_of_use": "not_reported", "improvement": "not_reported"},
  "sources": [],
  "uncertainty": [],
  "pending_human": [],
  "errors": [],
  "degradations": [],
  "limitations": [],
  "change_log": [],
  "runtime": {}
}
```

若 `case.json` 提供了 `output_contract`，这些键之外还必须原样回填该契约的全部键。

## 5. status 判定

| 情形 | status |
|---|---|
| 已由 Agent 完成全部分析且证据充分、自检通过 | `ok` |
| 骨架/部分分析已完成，仍有字段待补 | `partial` |
| 有题目但无可用材料支撑 | `insufficient_evidence` |
| 缺 `case.json` 且缺 `task.md` | `input_error` |

`status` 一旦为 `ok`，`uncertainty` 与 `pending_human` 必须为空或明确解释为何不构成降级。
