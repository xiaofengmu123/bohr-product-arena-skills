# 约定与 Schema（conventions）

本文件定义本 Skill 的固定契约：`result.json` 顶层结构、`boundary` 边界卡结构、动作枚举
语义、证据格式、范围与版本语义。脚本按此 schema 落盘与校验；模型按 SKILL.md 第 3 节产出
内容，脚本只做结构性校验，不做语义打分。

## 1. result.json 顶层结构

```json
{
  "case_id": "C03",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "runtime": {"started_at": "...", "ended_at": "..."},
  "input": {"input_dir": "...", "files": [...], "materials_dir": "...", "warnings": [...]},
  "output_contract": {"fields": [...], "source": "case.output_contract | default"},
  "turns": [ { "turn_id": "...", "request_quote": "...", "boundary": {...}, "deliverable": "...", "recorded_at": "..." } ],
  "evidence": [ {"turn_id": "...", "locator": "...", "quote": "..."} ],
  "sources": [],
  "uncertainty": [],
  "uncertainties": [],
  "pending_human": [],
  "change_log": [ {"ts": "...", "step": "init|record|check", "note": "..."} ],
  "errors": [],
  "degradations": []
}
```

- `case_id` + output_contract 字段 + 固定附加字段全部出现；契约字段未知值给 `null`/`[]`，
  不改名、不删除未知键。
- `status` 必须与实际完成度一致：缺项/漏轮用 `partial`；材料不足用 `insufficient_evidence`；
  输入坏/缺目录用 `input_error`；不得虚标 `complete`。
- `turns[].deliverable` 记录本轮真实主响应的最终版（纯文本或文件卡片路径）；不改写历史，
  同一 turn 再次 record 时覆盖同 id 条目（保留最新不可变快照）。

## 2. boundary 边界卡结构

```json
{
  "turn_id": "T01",
  "request_quote": "本轮请求原文（逐字）",
  "action": "faithful_translate",
  "action_confidence": "certain | needs_clarification",
  "object": "source.txt、原稿、P02",
  "object_refs": ["source.txt", "原稿", "P02"],
  "version": "original-prior | new-attachment | named-source | carry-over-unchecked",
  "version_refs": ["最初", "原稿"],
  "scope": "whole | section | sentence | unspecified",
  "scope_refs": ["只改", "首句"],
  "attachments": ["source.txt"],
  "composite": false,
  "clarification": null,
  "evidence": [{"locator": "turn.request", "quote": "..."}],
  "reasons": ["翻译 + 忠实/保留原意"],
  "term_hits": {"faithful": [...], "clean": [...], "translate": [...], "judge": [...], "explain": [...], "draft": [...]},
  "is_suggestion": true
}
```

`is_suggestion: true` 表示脚本产出的是**可解释的启发式建议**，最终裁定由模型结合对话历史、
附件与上下文按 SKILL.md 规则做出；模型裁定与脚本建议不一致时，以模型裁定为准，并把修正
理由写入 `reasons`。

## 3. action 动作枚举语义

| 值 | 含义 | 编辑规则是否介入 |
|-|-|-|
| `faithful_translate` | 忠实翻译：保留全部内容与判断 | 否（零编辑） |
| `verbatim_quote` | 原样摘录/引文：逐字交付 | 否（零编辑） |
| `clean` | 清稿/编辑：清理无据退让或按要求改写 | 是（仅授权范围） |
| `draft` | 起草：撰写新文本 | 是 |
| `judge_only` | 只作判断：只给结论 | 否（不编辑、不翻译） |
| `explain` | 概念解释：只解释 | 否 |
| `composite` | 复合：同轮多个交付件 | 逐项分别判定 |
| `ambiguous` | 无法唯一确定 | 先澄清，不交付 |

关键不变式：`faithful_translate` / `verbatim_quote` / `judge_only` / `explain` 四类
**禁止**任何编辑；`clean` / `draft` 只处理授权范围内内容。

## 4. 证据格式

每条判断/数值/引用必须挂证据，证据 = `locator`（定位）+ 逐字 `quote`（材料原文子串）：

- locator 取 `turn.request`、`materials/<file>#<行号或段落>`、`history.<turn_id>`；
- quote 必须是原文逐字子串，取不到标 `[无法解析]`，不得自行概括代替；
- 同一判断可挂多条证据；冲突证据并列并标 `[冲突待确认]`。

## 5. scope 范围语义

`scope` 表示**处理/交付范围**：

- `whole`：全文/整篇；
- `section`：一段/一节；
- `sentence`：一句/首句；
- `unspecified`：未指明。

区分两类约束：`clean` 动作下 `scope` 是**编辑授权范围**（只改该范围，其余保持原样）；
`faithful_translate`/`verbatim_quote` 下 `scope` 是**输出长度约束**（只给一段 ≠ 只译一段）。

## 6. version 版本语义

| 值 | 含义 |
|-|-|
| `original-prior` | 最初/之前/上一轮的源（显式「最初/原来/上一轮」） |
| `new-attachment` | 本轮新附件（显式「刚发来/这次附件/改用」） |
| `named-source` | 指名文件，但需结合历史判断新旧 |
| `carry-over-unchecked` | 未显式指定，需人工/对话历史确认 |

版本追踪不跨案例：案例间历史清空，版本注册表随之重置。
