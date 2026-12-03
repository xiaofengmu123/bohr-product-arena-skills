# 约定与 Schema（conventions）

## 1. 目录与路径

| 路径 | 内容 |
|-|-|
| `/input/case.json` | 任务说明、`output_contract`、材料清单与约束 |
| `/input/task.md` | 题面与评分/运行约定 |
| `/input/**` | 研究记录、讨论提纲等材料（不假设固定文件名） |
| `/app/work/` | 中间产物：证据索引、审计/检查报告、带标记草稿 |
| `/app/output/` | 最终产物：`discussion.md`、`result.json` |

## 2. 认知状态（epistemic_status）

每条 claim 必须六选一，直接决定正文写法：

| 状态 | 含义 | 正文写法 |
|-|-|-|
| `fact_established` | 研究事实（有观察/结果） | 平实陈述，动词强度与证据一致 |
| `fact_reported` | 设计边界 / 阴性结果 / 真实限制 | 保留，按材料表述 |
| `unverified_question` | 提纲待核实问题/假设 | 保持开放问题（是否/会不会/有待…），不写成缺陷 |
| `future_direction` | 未来建议 | 写"后续可…/值得进一步…"，不写成当前不足 |
| `not_reported` | 材料未报告的信息 | 写"未评估/未报告"，禁止编造成具体缺陷 |
| `conflict` | 材料间冲突 | 并列各方 + 来源，标冲突待确认 |

动词强度对应：明确结论→表明/证实；初步证据→初步表明/提示；相关/关联→不写因果；观察性→
"观察到/与…相关"，不写干预因果。

## 3. 内联标记（仅 work/draft_traced.md）

- `[S:claim_id]`：挂证据索引中的 claim，一个事实性句子至少一个；复合句可多挂。
- claim_id 命名：`S1, S2, …` 或按主题 `S_method, S_limit`，只允许字母/数字/`_-.`。
- 起草期遗留待核：`[待确认]` / `[缺失]` / `[冲突待确认]` / `[无法解析]`，收口前必须
  处理（改定、补来源或写入 `uncertainty`）。
- finalize 会去除全部 `[S:]` 与上述遗留标记，产出干净正文；其他 `[数字]` 引用按文体保留。

## 4. evidence_index.json（work）

```json
{
  "case_id": "…",
  "created_at": "ISO8601",
  "materials": [{"path": "…", "kind": "text|unparsed|skipped_oversize", "chars": 0, "sha256": "…"}],
  "claims": [
    {"claim_id": "S1", "epistemic_status": "fact_established",
     "locator": "materials/record.md#L3", "quote": "材料原文字串", "topic": "主要终点"}
  ],
  "citations": [],
  "outline_items": [{"text": "提纲原句", "source_status": "事实|待核实|未来建议", "claim_id": "S2"}],
  "gaps": [],
  "conflicts": []
}
```

- `quote` 必须是材料逐字原文字串；取不到写 `[无法解析]`，不得 paraphrase 后冒充原文。
- `locator` 用 `相对路径#段落/行` 或 `段落N`，能指回材料位置即可。

## 5. result.json（output）

```json
{
  "case_id": "…",
  "<output_contract 全字段>": "…",
  "status": "complete|partial|insufficient_evidence|input_error|failed",
  "sources": [{"claim_id": "S1", "epistemic_status": "…", "locator": "…", "quote": "…", "topic": "…"}],
  "fact_source_map": {"S1": {"locator": "…", "quote": "…", "epistemic_status": "…"}},
  "uncertainty": [{"kind": "…", "note": "…", "locator": "…", "claim_id": "…"}],
  "pending_human": [],
  "change_log": [{"ts": "ISO8601", "step": "init|finalize|merge", "note": "…"}],
  "errors": [],
  "degradations": [],
  "runtime": {"started_at": "…", "finished_at": "…", "seconds": 0}
}
```

- output_contract 字段：以 case.json 的 `output_contract` 为准，未知键不删不改名，缺失值 null。
- `status` 判定：输入缺材料→`insufficient_evidence`；坏 JSON→`input_error`；正文未产出/写盘失败→
  `failed`；存在 error 级审计问题或遗留缺口→`partial`；否则 `complete`。
- `sources`/`fact_source_map` 只含正文实际引用且 locator+quote 完整的 claim。

## 6. 字数口径

- 中文按字、英文按词，合计 = 中文字符数 + 英文/数字词元数。
- 范围来自 case.json / task.md / 材料中的"字数 300-500 字 / 300-500 words"等表述；
  找不到范围则只报告字数、不判超限。
- finalize 统计去除内联标记后的干净正文。

## 7. 防御性表达审计分级

| 级别 | 触发 | 处置 |
|-|-|-|
| error | 待核实/未报告/未来建议被写成具体缺陷；悬空 `[S:]`；claim 缺 locator/quote/状态 | 必须修 |
| warn | 无来源缺陷/退让；有依据发现被过度削弱；待核实未以开放问题呈现 | 逐条复核：补来源、改写或删除 |
| info | 未来方向句未挂 claim_id | 建议补挂 |

审计只做启发式提示，最终由成稿回读与人工复核决定；**不按否定词数/删除字数计分**，准确稿可保持。
