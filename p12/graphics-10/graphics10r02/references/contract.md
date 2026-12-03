# result.json 契约与证据语义

本文件定义 `result.json` 每个顶层字段的语义、证据 status 五态与阶段预算账本，
供 validate 与人工复核参照。字段名与 SKILL.md §3 一致；case.json.output_contract
含同名字段时以 case 为准回填，本包字段与其合并、不覆盖已给值。

## 1. 顶层字段语义

| 字段 | 类型 | 语义 |
|-|-|-|
| case_id | string | 案例标识；读不到填 `unknown` |
| status | string | `complete`/`partial`/`failed`；诚实反映完成度 |
| primary_outputs | array | 主交付物清单，每项 path/kind/sha256 |
| editable_source_files | array | 可编辑源文件（SVG 等），editable_text 标识文本是否可编辑 |
| export_files | array | 导出件，含 format/width_px/height_px/dpi/color_space/font_check/tool |
| file_checks | array | 逐文件检查结果，含 readings/targets/issues/passed |
| provenance | array | 图元/文件与证据的互指（element/kind/evidence_id/source_ref/mapping/confirmed） |
| evidence_map | array | 证据条目，含 id/claim_kind/claim/source_ref/locator/quote/status/maps_to |
| sources | array | 输入来源清单，含 ref/path/used_for/locator |
| uncertainty | array | 不确定项，含 item/reason/impact/mitigation |
| pending_human | array | 需人工确认项 |
| errors | array | 运行错误，含 code/message/file |
| degradations | array | 降级项，含 item/fallback/reason |
| change_log | array | 变更记录，含 time/action/detail |
| budget | object | 阶段预算账本（见 §3） |
| runtime | object | started_at/case_keys/tool_versions |

所有数组为空时必须说明原因（写入对应字段或 uncertainty），不得静默省略。
validate 至少校验：case_id 存在、status 合法、evidence_map 每条都有 locator 与
quote、导出件路径在 /app/output 下真实存在、JSON 可解析。

## 2. 证据 status 五态

| status | 含义 | 要求 |
|-|-|-|
| confirmed | quote 直接支持 claim | locator + 逐字 quote 齐全 |
| inferred | 合理推断 | notes 写明推理链，quote 给推断依据 |
| pending_human | 需人工判断 | 说明待确认点 |
| conflict | 两来源不一致 | 冲突双方都记录，notes 写分歧 |
| not_reported | 材料未记载 | 用于显式负向核验（如「无 DPI 字段」） |

检查类结论（本 Skill 主要证据）的 locator 用结构化定位（如 `{"anchor": "PNG pHYs chunk"}`），
quote 写实际读到的字节/字段值；来源类结论用文件路径 + 页码/锚点。二者都不得为空。

## 3. 阶段预算账本（budget）

`budget.json` 与 result.json.budget 同构，是「时间预算与早落盘」变体的可检验载体：

```json
{
  "started_at": "ISO8601",
  "deadline_s": 900,
  "request_limit": 64,
  "phases": [
    {"phase": "scaffold", "deadline_s": 180, "requests": 8, "state": "done",
     "started_at": "ISO8601", "ended_at": "ISO8601"}
  ]
}
```

- `deadline_s` 为相对 started_at 的截止秒数，阶段 0 必须在 180 秒内完成并落盘
  partial result.json。
- 每个阶段开始时读账本，计算 `remaining_s = deadline_s - elapsed`；超过阶段截止即
  置该阶段 state=`frozen`，停止新探索、进入收尾（SKILL.md §4）。
- state 取值：`pending`/`running`/`done`/`frozen`。`frozen` 表示因预算到点而放弃
  剩余增量，这是诚实的降级记录而非失败。

## 4. 证据互指约定

- `provenance[].evidence_id` 与 `evidence_map[].id` 一一对应；渲染/导出记录通过
  `maps_to` 关联到具体文件或图元。
- SVG 交付件的 `data-evidence-id` / `data-source-ref` 属性承载同一证据 id，使图元
  与证据可机器复核（本包用于导出件元数据，绘图包用于图元）。
- 冲突、缺失一律显式记录，不静默合并或隐藏。

## 5. 可复核性要求

1. 每个 `readings` 数值都能回到 `evidence_map` 一条（locator + quote）。
2. 每个 `export_files` 都能回到 `change_log` 至少一条 export 动作。
3. 每个 `degradations`/`errors`/`uncertainty` 都能在 change_log 找到触发动作。
4. 不得出现来源不存在的文件路径、工具版本、DOI 或评测分数。
