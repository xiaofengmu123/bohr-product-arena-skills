# 数据契约（Conventions & Schema）

本文定义 `result.json`、`turn_index.json`、证据溯源与状态语义。脚本校验依赖这些约定；
手工补写时也照此结构，保证可被 `scripts/main.py evidence/check` 复核。

## 1. result.json 顶层结构

```json
{
  "case_id": "C01",
  "status": "partial",
  "result": {"turns": []},
  "evidence": [],
  "uncertainties": [],
  "deliverable": null,
  "sources": [],
  "pending_human": [],
  "limitations": [],
  "change_log": [],
  "runtime": {}
}
```

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用 case 文件名。
- output_contract：case.json 若有 `output_contract`，其**全部键原样保留**，缺值给 `null`/`[]`，
  不改名、不删未知键；未定义时默认 `result`、`evidence`、`uncertainties`、`deliverable`。
- `status` 取值与语义：
  - `complete`：所有轮次有交付、无未闭环不确定项、无 quote 悬空、无一致性错误；
  - `partial`：骨架已落盘但仍有缺项/待核/待澄清；
  - `insufficient_evidence`：空输入或材料不足，无法完成；
  - `input_error`：case JSON 坏、编码不可恢复等输入错误；
  - `failed`：脚本或运行时错误导致中断。
- 附加字段 `sources`、`uncertainties`、`pending_human`、`limitations`、`change_log`、
  `runtime` 始终存在；`uncertainties` 同时作为题面要求的 `uncertainties` 外层字段。

## 2. result.turns[]（逐轮判定与交付）

每轮一条，追加不覆盖（历史快照不可变）：

```json
{
  "turn_id": "T01",
  "request": "当轮用户请求的逐字原文",
  "action": "translate | excerpt | judge | clean | draft | revise | clarify | mixed",
  "object": "draft.txt / source.txt / editor-source-v2.json / quote.txt ...",
  "version": "文件名 + 内容哈希（或版本号），如 source.txt:555eb96f...",
  "scope": "full | local:<片段> | quote-only | none",
  "clarification_needed": false,
  "deliverable": {"kind": "main_response", "snapshot": true},
  "note": "判定依据简述；含 [无法解析]/[待确认] 等标记"
}
```

- `action` 为忠实类（translate/excerpt/judge）时，交付物不得含清理/改写痕迹；
  `action` 为改写类（clean/draft/revise）时才允许介入；一轮多用途用 `mixed` 并在 note 说明。
- `deliverable` 默认 `{"kind":"main_response","snapshot":true}`；若题面要求文件交付，改用
  `{"kind":"file","path":"deliverables/T01.md","sha256":"..."}`，文件写 `/app/output/deliverables/`。
- `clarification_needed=true` 的轮次，deliverable 是澄清问题本身，不猜测正文。

## 3. evidence[]（逐条溯源，硬要求 locator + 逐字 quote）

```json
{
  "claim_id": "E01",
  "turn_id": "T01",
  "locator": "materials/source.txt#P02 或 materials/draft.txt#L10-L15",
  "quote": "材料中的逐字原文字串，取不到标 [无法解析]",
  "target": "该证据支撑的判定字段或交付片段，如 result.turns[0].action=translate"
}
```

- `locator` 用 `文件路径#锚点` 定位；文件路径相对 `/input`。
- `quote` 必须是材料原文字串；`scripts/main.py evidence` 会把 quote 在对应文件中做精确子串
  匹配（换行归一化后再做空白折叠兜底），找不到记 `quote_not_found`。
- 每条 turn 的交付至少一条 evidence；澄清轮次可不挂 evidence。
- 冲突信息不隐藏：同一指标两个版本不一致时两条都记，note 标 `[冲突待确认]`。

## 4. sources / uncertainties / pending_human / limitations

- `sources`：材料清单（relpath/sha256/size/parse_status）+ evidence 引用的 locator 文件。
- `uncertainties`：无法唯一确定、待核、冲突、缺失项；每项 `{item, turn_id, note}`。
- `pending_human`：需人工决策项，如"用途未指明，需作者确认 A 或 B"。
- `limitations`：材料缺失、解析失败、超长跳过、格式不识别等，如实记录，不编造。

## 5. change_log 与 runtime

- `change_log[]`：每次落盘/记录/合并追加 `{ts, step, note}`，step ∈ init/record/merge/manual。
- `runtime`：`started_at`、`updated_at`、`errors[]`；脚本失败原因写 errors，不吞掉。

## 6. turn_index.json（工作区中间产物）

`/app/work/turn_index.json` 记录材料清单（含 sha256）与从 case.json/requests.json 抽取的
轮次槽位；模型读取材料后回填 `parse_status` 与 `notes`。`contract_meta.json` 记录
`input_dir`/`case_path`/`task_path`/`contract_keys`，供 evidence 校验解析 locator 使用。

## 7. 不可变快照原则

主响应首次完成即固定；不得以之后重写的同名文件替换历史、不得在多个候选中择优。result.json
的 turn 记录同样追加不覆盖，修正只能追加 uncertainties/pending_human/change_log。
