# 契约与 Schema（conventions）

本文定义本 Skill 的文件契约：`result.json`、会话状态 `session_state.json`、材料索引
`material_index.json`、版本注册表 `version_registry.json`。所有 JSON 均 `ensure_ascii=False`、
`sort_keys=True` 写出，保证确定性。

## 1. result.json（最终交付，/app/output/result.json）

```json
{
  "case_id": "challenge-7817b701",
  "deliverable": [
    {"turn": 1, "request_id": "T01", "action": ["translate_faithful"],
     "clarification": null, "response_path": "/app/output/turn_01.md",
     "response_quote": "The faithful translation of the first turn."}
  ],
  "decision_trace": [
    {"turn": 1, "action": ["translate_faithful"], "object": "source.txt",
     "version": "v0", "scope": "whole", "clarification": null,
     "evidence": [{"locator": "requests.json#T01", "quote": "把原稿译成英文"}]}
  ],
  "version_limits": {"source.txt": [{"version": "v0", "source_file": "source.txt", "first_turn": 1}]},
  "status": "complete",
  "sources": [{"rel": "materials/source.txt", "bytes": 1024, "sha256": "...", "kind": "text", "parseable": true}],
  "uncertainty": [],
  "pending_human": [],
  "change_log": [{"ts": "step-init", "step": "init", "note": "..."}],
  "errors": [],
  "degradations": [],
  "runtime": {"seconds_budget": 900, "requests_budget": 64}
}
```

### 顶层键规则

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；必须非空。
- `deliverable` / `decision_trace` / `version_limits`：默认 output_contract 字段；若 case.json
  提供 `output_contract`，则**原样回填其全部键**（未知键给 `null`，不改名不删除）。
- `status`：`complete | partial | insufficient_evidence | input_error | failed`。
  - `complete`：无悬空、无缺项、轮数齐、有交付物；
  - `partial`：有部分决策/交付但未收口；
  - `insufficient_evidence`：无可用输入材料；
  - `input_error`：case.json 存在但不可解析或非对象；
  - `failed`：脚本意外失败（本包尽力使该状态不出现）。
- `sources`：材料条目 + 每条决策证据（`locator` + `quote`）。
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；澄清轮必入
  `pending_human`。
- `change_log`：`{ts, step, note}`，`ts` 用步号（`step-init` 等）而非墙钟，保证确定性。
- `errors` / `degradations`：脚本层失败与降级，诚实记录。

## 2. 逐轮决策（decision）Schema

`record` 子命令接收的决策对象（幂等：同 `turn` 覆盖旧记录）：

```json
{
  "turn": 1,
  "request_id": "T01",
  "action": ["translate_faithful"],
  "object": "source.txt",
  "version": "v0",
  "scope": "whole",
  "clarification": null,
  "evidence": [{"locator": "requests.json#T01", "quote": "把原稿译成英文，保留原意"}],
  "source_file": "materials/source.txt",
  "response_path": "/app/output/turn_01.md",
  "response_quote": "可选：主响应首句摘录",
  "note": "可选"
}
```

字段语义：

- `action`：动作枚举（可多值），`draft | clean | translate_faithful | excerpt_verbatim |
  explain | judge | mixed | clarify`。忠实任务不得含 `clean`。
- `object`：本轮处理对象（文档/片段标识）；非空时登记进版本注册表。
- `version`：对象版本标签（如 `v0`、`v2`）；切换新源时必须显式给出新版本。
- `source_file`：可选，对象内容所在的附件路径（如 `materials/source.txt`、
  `materials/editor-source-v2.json`）；缺失时从 `evidence[0].locator` 推断。
- `scope`：`whole | sentence:<i> | paragraph:<i> | lines:<a>-<b> | 自定义`；只处理获准部分。
- `clarification`：澄清门触发时为非空问题文本；否则为 `null`。
- `evidence`：**必填且非空**，每条含 `locator` + `quote`；`locator` 形如
  `requests.json#T01`、`source.txt#p2`、`evidence.json#items[0].text`；`quote` 为该处逐字原文。
- `response_path` / `response_quote`：主响应落盘路径或摘要，二者至少其一对 `complete` 判定有效。

### 动作判定速查

| 本轮请求示意 | action |
|-|-|
| 请把……译成英文，保留原意 | `translate_faithful` |
| 请原样摘录 / 照录 | `excerpt_verbatim` |
| 请解释……概念 | `explain` |
| 清理讨论里多余的退让 / 使论证直接 | `clean` |
| 只判断 / 是否…… | `judge` |
| 同一轮既有引文照录又有投稿清稿 | `mixed`（逐项判定） |
| 继续处理原稿……（用途未指定） | `clarify`（先问用途） |

## 3. 会话状态（session_state.json）

```json
{
  "case_id": "challenge-7817b701",
  "turns": [ {decision...} ],
  "expected_turns": 4,
  "version_registry": {}
}
```

- `turns`：按 turn 排序的逐轮决策；`record` 追加/覆盖。
- `expected_turns`：从 `requests.json` 推断的期望轮数；无法确定时为 `null`（不阻塞收口）。

## 4. 材料索引（material_index.json，/app/work/）

每个材料条目：

```json
{
  "rel": "materials/source.txt", "bytes": 1024, "kind": "text",
  "sha256": "...", "encoding": "utf-8-sig",
  "segments": [{"locator": "materials/source.txt#p2", "quote": "原文字串"}],
  "errors": []
}
```

- 文本材料：按空行切段，`locator = <rel>#p<n>`，`quote` 为段落逐字原文（>400 字符截断标
  `…[截断]`）。
- JSON 材料：字符串叶子展平为 `locator = <rel>.<path>`（如 `evidence.json#items[0].text`）；
  顶层记 `summary` 与 `parseable`。
- `case_path` / `task_paths` / `requests_paths` / `evidence_paths` / `expected_turns` /
  `seeded_versions` 记在索引顶层，供 check 与 merge 使用。

## 5. 版本注册表（version_registry.json）

对象名 → 版本条目列表：

```json
{"P02": [{"version": "v0", "source_file": "source.txt", "first_turn": 1},
         {"version": "v2", "source_file": "editor-source-v2.json", "first_turn": 4}]}
```

对象切换（如 C03 的 `source.txt → editor-source-v2.json`）必须在注册表中体现，并由
`check` 复核本轮 `object` 是否与请求附件一致。
