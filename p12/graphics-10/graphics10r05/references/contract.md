# 输出契约对齐规范（contract）

本包与参考实现的关键差异：**不把 result.json 的字段硬编码成一张固定表**，而是在运行时从
`/input/case.json`（或 `task.md` 的 fenced JSON 块）解析 `output_contract`，再逐字段对齐。
这样做能覆盖隐藏测试案例中契约字段名/必填项不同的情况。

## 1. 契约发现顺序

1. `case.json` 顶层键 `output_contract` → `output` → `contract` → `result_schema`。
2. `case.json` 的 `spec/task_spec/task` 下同名键。
3. `task.md` 中 ` ```json ... ``` ` 块内带 `output_contract/fields/required_fields` 的对象。
4. 都没有 → `contract.found=false`，按内置最低契约生成，并在 `uncertainty` 中显式标注。

## 2. 归一化规则

契约可能是以下三种形态，`parse_output_contract` 统一归一化为
`{found, required_fields[], required_files[], field_specs{}, source}`：

- **dict 带 fields 清单**：`required_fields/fields/result_fields/required/mandatory/keys`
  任一为 list，逐项读取（项可为字符串或 `{"name": ...}`）。
- **dict 不带 fields 清单**：把顶层键（排除文件类键）当作字段名。
- **list / 字符串**：直接当作字段名清单。

文件类键 `required_files/files/artifacts/outputs/deliverables` 归一化为 `required_files`。

## 3. 逐字段对齐

- 内置已知字段（`case_id/status/primary_outputs/editable_source_files/export_files/
  provenance/evidence_map/sources/uncertainty/pending_human/errors/degradations/
  change_log/runtime/contract_check`）给真实值。
- 契约声明但本包无内置语义的字段：**按 `null` 回填**，并在 `degradations` 说明原因，
  绝不静默省略。Agent 应依据材料手工补全这些字段后再置 status。

## 4. result.json 字段语义

| 字段 | 类型 | 语义 |
|-|-|-|
| case_id | string | 案例标识，缺失填 `unknown` |
| status | string | `complete / partial / failed`，诚实反映完成度 |
| primary_outputs | list | 主产物 `{path, kind}` |
| editable_source_files | list | 可编辑源文件 `{path, kind, layers, editable_text, note}` |
| export_files | list | 导出件 `{path, format, tool, status, ...检查参数}` |
| provenance | list | 图元↔证据映射 `{element, kind, evidence_id, source_ref, mapping, confirmed}` |
| evidence_map | list | 证据条目 `{id, claim_kind, claim, source_ref, locator, quote, status, basis, maps_to}` |
| sources | list | 去重来源 `{ref, locators}` |
| uncertainty | list | `{item, reason, impact, mitigation}` |
| pending_human | list | 需人工确认项 |
| errors / degradations | list | 错误 / 降级记录 |
| change_log | list | `{time, action, detail, status}`，每个阶段动作都追加 |
| runtime | dict | `{started_at, finished_at, input_summary}` |
| contract_check | dict | `{contract_found, source, required_fields, required_files, alignment, missing_fields, missing_files}` |

## 5. evidence_map 证据状态五态

`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
`pending_human`（需人工）、`conflict`（多来源不一致，都记录）、
`not_reported`（材料未记载，用于显式负向核验）。每条必须含 `locator` 与逐字 `quote`。

## 6. 交付前核对清单（逐条勾选）

- [ ] result.json 中 `output_contract.required_fields` 的每个字段都存在（未知字段为 null 也算存在）
- [ ] `output_contract.required_files` 的每个文件都真实生成于 `/app/output/`
- [ ] `contract_check.alignment == "ok"`（`validate` 无 errors）
- [ ] change_log 覆盖 scaffold/extract/render/export/merge 各阶段，含 ISO8601 时间
- [ ] 每个关键实体/关系/数值都有 evidence_map 条目且 locator + quote 齐全
- [ ] 图元通过 `data-evidence-id`/`data-source-ref` 指回证据，可机器复核
- [ ] 空输入/坏 JSON/缺渲染器三种降级路径都有合法 result.json，不崩溃
