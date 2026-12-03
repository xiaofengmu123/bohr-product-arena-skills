# 评分维度对齐与工作模板

本文件是 `SKILL.md` 的补充参考，说明本版技能如何把题目的评分维度逐条变成可执行的流程动作、可检查的产物字段和可复用的模板。运行时不要求模型背诵本文件；模型只需按 `SKILL.md` 的阶段执行，并用下面的模板产出 `/app/work/` 内容，脚本负责确定性组装与校验。

## 1. 六类要点 → 产物字段 → 自检项的完整映射

题目要求结果覆盖六类要点：问题拆解、检索覆盖、证据回链、冲突证据、综合结论、研究空白。本技能用结构化字段承载这六类，使"是否覆盖"能被 `selfcheck` 机器判定，而不是靠文字自述。

| 六类要点 | 承载字段 | 自检项 | 判定口径 |
|---|---|---|---|
| 问题拆解 | `decomposition[]` | V4 | ≥2 个子问题，每个有 `question`，`depends_on` 全部命中已有 id |
| 检索覆盖 | `search_plan.phases[]` | V5 | 阶段非空、`order` 严格递增、每阶段有 `stop_condition`、来源范围不重复 |
| 证据回链 | `evidence_matrix[]` + `conclusions[].evidence_ids` | V7/V8 | 每条结论的 `evidence_ids` 命中证据矩阵；每行证据有 `locator` 与逐字 `quote` |
| 冲突证据 | `uncertainty.conflicts[]` | V10 | 每条并列 `source_a/source_b/issue/resolution`，未静默择一 |
| 综合结论 | `research_product.summary` + `conclusions[]` | 综合判断 | summary 非空且 conclusions 非空、与研究问题一致 |
| 研究空白 | `uncertainty.gaps[]` + `pending_human[]` | V11 | 每条带 `description`+`basis`（或 `item`+`reason`），非套话 |

`selfcheck` 额外输出 `rubric_coverage`（由 `_live_rubric_coverage` 从结果实时计算），六类各给 `covered` 布尔值，直接对应评分维度"结果完整性 5 分"。

## 2. decomposition.md 模板

每条子问题必须"可独立检索"，并把依赖写成有向无环图（DAG）的边。

```markdown
# 问题拆解

研究问题：<原句>

## 子问题
- SQ1：<研究对象 + 检索动作，可独立检索>
  - depends_on: []
- SQ2：<比较/机制/时间范围>
  - depends_on: [SQ1]
- SQ3：<证据要求/纳排标准>
  - depends_on: []

## 依赖说明
SQ2 依赖 SQ1 的结果（先确定现象，再查机制）；SQ3 可与 SQ1 并行。
```

拆解质量要求：不是把原句改写成关键词，而是识别"研究对象、机制、方法、时间范围、比较关系、证据要求"六要素，并为每个要素分配可执行的检索动作。

## 3. search_plan.md 模板

```markdown
# 检索计划

## 阶段
- P1（order=1，前置）：子问题 [SQ1]
  - query: <检索式>
  - source_scope: <材料文件 / 检索源范围>
  - stop_condition: <停止条件，如"拿到效应量即可停">
- P2（order=2，依赖 P1）：子问题 [SQ2]
  - query: <检索式>
  - source_scope: <…>
  - stop_condition: <…>
- P3（order=2，与 P2 并行）：子问题 [SQ3]
  - …

## 停止规则
- <全局停止条件，如"所有子问题都拿到至少一条逐字证据即停">
- <无边际收益的追加检索停止条件>

## 去重规则
- 同一来源范围只检索一次；不同子问题复用同一份材料时在 evidence_cards 中按页/段去重。
```

## 4. evidence_cards.jsonl 模板（每行一条）

```json
{"id":"E1","subquestion_ids":["SQ1"],"source":"materials/paper.pdf",
 "locator":{"unit_type":"page","unit_id":"p3 §2.2"},
 "quote":"<逐字取自材料的句子>","claim":"<该句支持的论断>",
 "judgment":"supports","reason":"<为何支持该论断>","conclusion_ids":["C1"]}
```

**逐字纪律**：`quote` 必须与材料文本完全一致（允许合并换行为空格）。若 PDF 无文本层，`judgment="extraction_failed"`，不要硬读像素值，改为 `pending_human` 请求 OCR/人工。

## 5. tool_trace.jsonl 模板（每行一条）

```json
{"id":"T1","tool":"pdf_text","params":{"path":"materials/paper.pdf"},
 "result_summary":"提取到第3页结果段","status":"ok","retries":0,"ts":"2026-01-01T00:00:00Z"}
```

记录每次工具调用的输入参数、返回摘要与失败重试，使中间产物可被下一步直接使用、整条路径可被他人复跑。失败重试用 `status=retry` + `retries=n`，最终失败用 `status=failed` 并写 `result_summary` 说明原因。

## 6. payload.json（交给 merge 的最小可验证示例）

`payload.json` 只写本阶段确定下来的键，其余由 `deep_merge` 保留。列表实体（`decomposition`、`tool_trace`、`evidence_matrix`、`conclusions`、`conflicts`、`gaps`、`pending_human`）按 `id` 幂等 upsert，可安全多次增量 merge：

```json
{
  "status": "partial",
  "research_question": "…",
  "research_product": {"type":"synthesis","question":"…","summary":"…",
    "conclusions":[{"id":"C1","text":"…","evidence_ids":["E1"],"strength":"inferred"}]},
  "decomposition": [{"id":"SQ1","question":"…","depends_on":[]}],
  "search_plan": {"phases":[{"id":"P1","order":1,"subquestion_ids":["SQ1"],
    "query":"…","source_scope":"…","stop_condition":"…"}],
    "stop_rules":["…"],"dedup_rule":"…"},
  "evidence_matrix": [{"id":"E1","subquestion_ids":["SQ1"],"source":"…",
    "locator":{"unit_type":"page","unit_id":"p3"}, "quote":"…","claim":"…",
    "judgment":"supports","reason":"…","conclusion_ids":["C1"]}],
  "uncertainty": {"conflicts":[{"id":"X1","source_a":"…","source_b":"…",
    "issue":"…","resolution":"…","status":"undetermined"}],
    "gaps":[{"id":"G1","description":"…","basis":"…"}]},
  "sources": [{"source":"…","role":"primary"}],
  "pending_human": [{"id":"H1","item":"…","reason":"…"}]
}
```

## 7. 增益如何证明（不给平台预设答案）

使用增益由平台在相同输入下对照"基础 Agent"与"加载本 Skill 的 Agent"判定。本技能能证明增益的机制是**机器可查的自检**：同一输入下，若拆解、证据回链率、冲突并列、空白带依据均满足 V4–V13，即形成可复核的增益证据；文字自述不替代运行证据，因此一切以 `result.json` 的字段与 `selfcheck` 的 PASS 为准。
