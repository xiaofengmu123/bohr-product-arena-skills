# slides-01 契约与中间表示规范

本文件定义 Skill 的三份结构化中间产物与最终 `result.json` 的字段。所有字段
都可由 `scripts/main.py validate` 校验；引用关系（plan → figure_model →
source_model）是可复核的，这是本包区别于「一次性切段落贴页」的核心。

## 0. 状态码

| status | 含义 |
|---|---|
| `ok` | 主线完整、每页有证据、产物齐备，无未决缺口 |
| `partial` | 已交付可交接产物，但存在缺口/降级/待人工确认 |
| `insufficient_evidence` | 材料不足以支撑完整主线，只列出缺口，不填充示例 |
| `input_error` | case.json 缺失/坏 JSON、材料无法解析等输入性失败 |

诚实优先：没有证据就写 `insufficient_evidence`，绝不编造数值或软件状态。

## 1. source_model.json（文档结构 + 逐字证据清单）

```json
{
  "case_id": "…",
  "document": {"source_id": "materials/paper.pdf", "title": "…",
               "pages": 12, "format": "pdf"},
  "sections": [{"id": "s1", "heading": "Abstract", "locator": "p1",
                "role": "abstract"}],
  "claims": [{"id": "c1", "text": "一句话主张", "locator": "p3 §2.1",
              "quote": "逐字原文（含数字单位）", "numeric_inference": false}]
}
```

- `sections[].role` ∈ {abstract, intro, methods, results, discussion,
  conclusion, other}；用于判断主线是否按「问题→方法→结果→讨论→结论」重排，
  而非按段落顺序搬运。
- `claims[].quote` 必须逐字取自材料，不得改写。

## 2. figure_model.json（图/表/公式/示意图清单，先于 plan 建立）

```json
{
  "case_id": "…",
  "items": [{
    "id": "fig-3", "number": "Fig. 3", "caption": "逐字图注",
    "kind": "data", "is_experimental": true,
    "locator": "p7 §3.2", "source_id": "materials/paper.pdf",
    "quote": "逐字图注/表头", "units": ["%"], "refs_in_text": ["p5 §2.4"]
  }]
}
```

- `kind` ∈ {figure, table, data, schematic, equation, photo}。**先建模、后引用**
  是防「图表编号错位」「示意图当数据」的关键：plan 只能引用这里已登记的条目。
- `is_experimental` 用于区分实验证据（figure/table/data）与示意图（schematic）；
  schematic 不得作为实验结论的唯一依据。

## 3. plan.json（页级叙事计划）

```json
{
  "case_id": "…", "audience": "…", "duration_min": 15, "max_pages": 12,
  "narrative": {"problem": "…", "method": "…", "results": "…",
                "discussion": "…", "conclusion": "…"},
  "slides": [{
    "page_id": 1, "role": "problem", "title": "研究问题",
    "claim": "一句话主张（含关键数字单位）",
    "points": ["短语1", "短语2"],
    "figure_refs": ["fig-3"],
    "evidence": [{"source_id": "…", "locator": "p7 §3.2",
                  "quote": "逐字原文", "kind": "data",
                  "fidelity": "verbatim", "uncertain": false}],
    "numeric_inference": false,
    "speaker_note": "过渡/强调/被问时的补充证据（不复读页面）"
  }]
}
```

- `role` ∈ {title, problem, method, results, discussion, limitation,
  conclusion, references}；页序必须形成可讲的叙事主线。
- 每页一个 `claim`，≤5 条 `points`，≤1 个主图/表。
- `evidence[]` 每项硬性要求 `source_id` + `locator` + 非空逐字 `quote`。
- `figure_refs[]` 必须能在 figure_model 中解析，否则 `validate` 报错。
- claim 中出现的数字+单位必须逐字命中某条 quote，否则必须
  `numeric_inference=true`（禁止静默改写）。

## 4. result.json 输出契约

必须回填 `case.json` 中 `output_contract` 的**全部键**（字段名以运行时为准，
缺 `output_contract` 时回退七字段），再加信封字段：

- `case_id`、`status`、`sources`、`uncertainty`、`pending_human`、
  `change_log`、`errors`、`degradations`、`exceptions`、`runtime`
- `artifacts`（pptx/pdf 路径与 pdf 页数）
- `intermediates`（三份中间表示路径或对象）
- `evidence_map`（页级证据映射，由 plan 生成）
- `compliance_checks`（自检结果）

`fill_contract_values` 会按字段名语义启发式回填契约键（如
`editable_source`→pptx 路径、`evidence_map`→evidence_map）；Agent 必须在
finalize 后逐键核对，无法判定的键保持 `null` 并记 `pending_human`。

## 5. 证据 fidelity 语义

| fidelity | 含义 |
|---|---|
| `verbatim` | quote 与页面文字逐字一致（含数字、单位、方法名） |
| `paraphrase` | 结论由原文改写而来，未改变事实 |
| `numeric_inference` | 数字经计算/换算，非逐字取自原文 |
| `inference` | 由多段材料综合推断，非单段原文 |

冲突信息两处都记并标 `source_conflict`；缺失写 `uncertainty`/`pending_human`。
