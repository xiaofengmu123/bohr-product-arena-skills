# 输出契约（result.json）

## 总则

`result.json` 是评分与复核的入口，必须可被 `json.loads` 解析，含 `case_id` 与 `status`。
若输入材料含 `output_contract`，其键**原样回填**（缺值给 `null`/`[]`，不改名、不删未知键）；
否则使用本文件定义的默认契约。

## 默认契约字段

```json
{
  "case_id": "string，从 case 材料提取；缺失为 unknown",
  "status": "ok | partial | insufficient_evidence | input_error",
  "title": "string，案例标题",
  "scenario_type": "literature_screening | figure_verification | data_handoff | generic",
  "summary": "string，一段摘要",
  "problem_analysis": {
    "roles": ["string，成员分工"],
    "handoff_pain": "string，配合在哪一步卡住",
    "research_impact": "string，对该研究的影响",
    "development_rationale": "string，为何值得接入 DSH",
    "evidence": [{"locator": "string", "quote": "string，逐字引用"}]
  },
  "plugin": {
    "name": "string",
    "type": "string，同上 scenario_type",
    "description": "string",
    "added_capability": "string，一位成员的材料另一位能接着用/核对/补充什么",
    "reliability": "string，共同产物与各自贡献如何核对",
    "files": ["string，插件产物文件相对路径"],
    "workflow": "string，成员间如何交接"
  },
  "real_use": {
    "collaborator_evidence": "string，无真实材料时为 not_reported",
    "measured_improvement": "string，无测量时为 not_reported",
    "cost_accounting": "string，计入整理/核对/维护成本后的收益"
  },
  "sources": [{"locator": "string", "quote": "string", "used_for": "string"}],
  "uncertainty": ["string"],
  "change_log": [{"time": "string", "action": "string"}],
  "errors": ["string"],
  "degradations": ["string"],
  "pending_human": ["string"],
  "limitations": ["string"],
  "runtime": {
    "start_utc": "string",
    "end_utc": "string",
    "elapsed_s": "number",
    "model_requests": "number|null"
  }
}
```

## 诚实性要求

- `status` 只写证据能支撑的档位：有完整可运行产物且关键证据齐全 → `ok`；
  产物部分缺失或真实使用证据缺位 → `partial`；无材料或无法支撑 → `insufficient_evidence`；
  输入无法解析 → `input_error`。
- `real_use` 三字段**无真实合作者材料时一律 `not_reported`**，并把缺项写入 `pending_human`。
- 禁止编造评测分数、批注、修订记录或 DOI/引用；缺失写 `not_reported` 或 `pending_human`。
- 冲突信息两处都记录并标 `source_conflict`，不隐藏。
