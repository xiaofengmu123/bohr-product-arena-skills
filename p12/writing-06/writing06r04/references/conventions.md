# 契约与规范（Conventions）

本文定义本 Skill 的标记语法、文件 schema、防御性表达分类法与判定规则。脚本
（`scripts/main.py evidence|check|merge`）按此 schema 做自动校验；手工核对仍以材料
逐字原文为准。

## 1. 文件与目录

| 路径 | 内容 | 何时写 |
|---|---|---|
| `/app/work/material_index.json` | 材料索引 + claims + protected + conflicts/gaps | Step 0 骨架，Step 1 补全 |
| `/app/work/changes.json` | 改动台账 `{"changes": [...]}` | Step 2 |
| `/app/work/evidence_report.json` | 证据校验报告 | Step 3 自动生成 |
| `/app/work/check_report.json` | 边界保护检查报告 | Step 3 自动生成 |
| `/app/work/extracted/` | PDF 抽取文本缓存 | Step 0 自动生成 |
| `/app/output/manuscript.md` | 完整修订讨论正文（含内部标记） | Step 2 |
| `/app/output/changes.md` | 面向作者的可读改动说明 | Step 2/4 |
| `/app/output/result.json` | 运行输出契约产物 | 全程增量维护 |

## 2. 标记语法

- `[A:edit_id]`：修订稿中的改动锚点，`edit_id` 在 `changes.json` 中定义。
- `[S:claim_id]`：事实锚点，`claim_id` 在 `material_index.json#claims` 中定义，
  该 claim 必须含 `locator` + 逐字 `quote`。
- `[Q:item_id]`：可选，受保护限定的显式锚点，`item_id` 在 `material_index.json#protected` 中定义。
- `[待确认]` / `[待核]` / `[缺失]` / `[冲突待确认]` / `[无法解析]`：待处理标记，
  必须同时写进 `result.json#uncertainties`，否则 `check` 会报错。

内部标记只用于可复核性；`result.result.text` 与面向作者的正文应为去掉标记后的干净文本。

## 3. 材料索引 schema（material_index.json）

```json
{
  "case_id": "…",
  "input_dir": "/input",
  "materials": [
    {"id": "M1", "path": "…", "name": "…", "ext": ".md", "size": 0,
     "sha256": "…", "text_path": "…", "parse_status": "ok|unparsed|empty",
     "kind": "research_record|manuscript|requirements|other", "preview": "…", "note": ""}
  ],
  "original_manuscript_id": "M2",
  "claims": [
    {"claim_id": "S1", "type": "finding|data|limitation|negative_result|suggestion|scope",
     "locator": "M1#结果", "quote": "材料的逐字原文"}
  ],
  "protected": [
    {"item_id": "P1",
     "type": "data|comparator|negative_result|design_limitation|reported_limitation|followup_suggestion|scope_boundary",
     "locator": "M2#讨论-第3段", "quote": "原稿逐字原文",
     "key_tokens": ["非随机设计", "n=128", "12%"]}
  ],
  "conflicts": [],
  "gaps": []
}
```

`key_tokens` 是自动边界核对的抓手：每个 token（数值、单位、关键术语、比较对象）都必须
仍在修订稿中逐字/归一化出现，否则 `check` 判为受保护要素丢失。token 要短而唯一，避免
整句。

## 4. 改动台账 schema（changes.json）

```json
{
  "changes": [
    {
      "edit_id": "A1",
      "type": "remove_unfounded_doubt|remove_strawman_self_denial|remove_vague_concession|soften_overclaim|retain_qualification|keep|reword",
      "locator": "原稿定位，如 M2#讨论-第2段",
      "quote_before": "原文逐字片段（必填，须能在原稿逐字定位）",
      "quote_after": "改后片段（纯删除可为空；非空须能在修订稿定位）",
      "reason": "一句话判定依据（删除/保留/改写的原因）",
      "material_locator": "材料定位，如 M1#记录-结果（删除/改写类必填）",
      "material_quote": "材料中的逐字依据（删除/改写类必填）"
    }
  ]
}
```

校验规则（`evidence` 命令）：

1. 每个 `[A:id]` 在台账中有且仅有一条定义，反之亦然；
2. `type` 必须在枚举内；`quote_before` 必填；
3. `remove_*` / `soften_overclaim` 必须带 `material_locator` + `material_quote`；
4. `quote_before` 必须在原稿（`original_manuscript_id` 指向的文件）中逐字定位；
5. 非空 `quote_after` 必须在去掉标记后的修订稿中定位；
6. 每个 `[S:id]` 有对应 claim，每个 `[Q:id]` 有对应 protected item。

## 5. 冗余防御性表达三分类（删除对象）

| 代码 | 类别 | 判定特征 | 处置 |
|---|---|---|---|
| D1 | 无据疑虑 | 材料未报告的风险/混杂，如"无法排除所有混杂因素"而记录未提混杂 | 删除；若需保留风险表述，改为材料有据的具体限制 |
| D2 | 强主张自否 | 先立过度主张再否定，如"或许普遍适用，但本研究只针对…" | 删除与证据强度不符的一侧，保留与证据一致的一侧 |
| D3 | 空泛退让 | 无具体依据的反复削弱，如"可能只是偶然""尚需更多研究"且无下一步 | 删除；若作者有具体后续建议则保留并具体化 |

## 6. 受保护清单（绝不删除，改强度须有据）

- `data`：数据、数值、单位、样本量、统计量与显著性；
- `comparator`：比较对象、对照、基线；
- `negative_result`：阴性/无效结果及其原文表述；
- `design_limitation`：非随机设计等真实设计限制；
- `reported_limitation`：研究明确报告的其他限制；
- `followup_suggestion`：作者的后续建议（具体下一步）；
- `scope_boundary`：题面授权范围之外的文本（方法/结果/摘要/参考文献等）。

## 7. 判定规则（删留唯一依据 = 材料是否支持）

1. 材料报告了该限定（设计特征 / 阴性结果 / 明确限制）→ **保留**，可精简但保留事实。
2. 材料未报告、或该疑虑与材料证据强度矛盾 → **删除**或改为与证据强度一致的表述。
3. 原文已合适 → **保持原样**（最小修改；改字数和删除量不构成质量）。
4. 存疑（无法判断是冗余还是必要）→ **保守默认：保留**，并标 `[待确认]` 写入
   `uncertainties`，交给作者复核。宁可多留一条待核，不可无据删除必要边界。

第 4 条是本包与"激进删改"方案的核心区别：R2 边界保护一旦误删真实限制，会触发评分
封顶；保守默认以极小代价保护科学边界。

## 8. result.json 顶层字段

```json
{
  "case_id": "…",
  "status": "complete|partial|insufficient_evidence|input_error|failed",
  "result": {"text": "完整修订讨论正文（无内部标记）", "format": "markdown",
             "path": "…", "changes_path": "…"},
  "evidence": {"changes": [], "protected": [], "sources": []},
  "sources": [],
  "uncertainties": [],
  "uncertainty": [],
  "pending_human": [],
  "limitations": [],
  "errors": [],
  "degradations": [],
  "change_log": [{"ts": "…", "step": "…", "note": "…"}]
}
```

- `case_id` 取自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- `result.text` 是 DW01/DW02 主产物（完整讨论正文），与 `manuscript.md` 去标记后一致；
- `uncertainties` 覆盖所有 `[待确认]/[待核]/[缺失]/[冲突待确认]/[无法解析]` 标记；
- `uncertainty` 为 `uncertainties` 的等价别名，二者内容保持一致；
- `limitations` 记录缺数据/缺软件/超长/无法解析等可解释的局限，不编造；
- `change_log` 记录 ts/step/note，从骨架到成稿留痕；
- `status` 由 `merge` 自动结算：无悬空、无受保护要素丢失、`result.text` 非空时为
  `complete`，否则 `partial`；无材料/坏输入保持 `insufficient_evidence`/`input_error`。
