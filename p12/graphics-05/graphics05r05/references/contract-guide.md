# output_contract 逐字段对齐指南（references/contract-guide.md）

本版 Skill 的侧重点是**输出契约完整**：`result.json` 的字段逐一对齐题目
`output_contract`，并额外带上 `status / sources / uncertainty / change_log`。
以下是实现约定，供评审与后续维护者核对。

## 1. output_contract 的抽取

运行时 `case.json` 里的 `output_contract`（或 `outputContract`）可能是：

- JSON-schema 式：`{"properties": {field: {required, type, description}}}`
- 字段映射式：`{field: {required, type}}`
- 字段名列表：`["figure", "report", ...]`
- 条目列表：`[{"name": "figure", "required": true, ...}]`

`core.extract_contract()` 统一规范化为
`{field: {"required": bool, "type": str, "note": str}}`，四种形态都兼容。

## 2. 回填规则

- **不丢键、不改名、不删未知键**：contract 里的每个字段都必须出现在 result.json。
- 缺值时按类型给默认值：`string -> ""`、`array -> []`、`object -> {}`、
  `number/boolean -> null`；已有值原样保留。
- `result.json["runtime"]["contract_fields"]` 记录契约字段清单，
  `missing_contract_fields` 记录本次回填时补的字段，供 `validate` 复核。

## 3. 必带扩展字段（评分项）

```json
{
  "case_id": "...",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "...", "kind": "..."}],
  "editable_source_files": [{"path": "...", "kind": "svg", "layers": true}],
  "export_files": [{"path": "...", "format": "png", "status": "ok|failed"}],
  "sources": [{"ref": "...", "path": "...", "locator": "...", "used_for": "..."}],
  "uncertainty": [{"item": "...", "reason": "...", "impact": "...", "mitigation": "..."}],
  "pending_human": [],
  "errors": [],
  "degradations": [],
  "evidence_map": [{"id": "...", "claim": "...", "source_ref": "...",
                     "locator": {...}, "quote": "...", "status": "confirmed"}],
  "provenance": [{"element": "...", "kind": "...", "evidence_id": "...",
                   "source_ref": "...", "mapping": "...", "confirmed": true}],
  "change_log": [{"time": "ISO8601", "action": "...", "detail": "..."}],
  "runtime": {"started_at": "...", "case_keys": [...], "contract_fields": [...]}
}
```

## 4. change_log 约定（本版重点）

- 每个管线命令（scaffold/extract/render/export/merge）成功执行后追加一条。
- 每条固定含 `time`（ISO8601）、`action`、`detail` 三个键。
- `detail` 如实记录：材料数、解析文件数、检出问题数、导出成功数、返工轮次。
- `change_log` 是「是否真的增量改进」的可核查证据，不得预写或伪造。

## 5. status 语义（诚实标注）

- `complete`：契约字段齐全且导出件全部成功
- `partial`：已有部分产物，但仍有缺口（如无导出器、有 pending_human 项）
- `failed`：关键步骤失败
- `insufficient_evidence`：输入材料不足，无法完成
- `input_error`：case.json 缺失或不可解析

## 6. 校验点（validate 命令）

1. result.json 存在且是合法 JSON；
2. `status` 在允许集合内；
3. `change_log` 为数组且每条含 time/action/detail；
4. `sources / uncertainty / pending_human` 存在；
5. 所有 `contract_fields` 都回填进 result.json；
6. 产物路径存在性核对（不存在记 warning，不阻断）。
