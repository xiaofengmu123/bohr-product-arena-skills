# 证据溯源契约（evidence contract）

本文定义本 Skill 的定位符、证据条目与结果字段的精确格式。所有关键结论、数值、
图元必须能按此契约回到材料中的逐字片段；无法回到原文的内容不得写成事实。

## 1. 定位符（locator）格式

统一格式：`p{页码}.{栏位}.b{块序号}`

| 字段 | 取值 | 含义 |
|---|---|---|
| `p{页码}` | 1 起 | PDF 物理页码（按阅读面，非打印标签） |
| 栏位 | `c1` / `c2` / ... 或 `span` | 阅读顺序中的第几栏（从左到右，1 起）；跨栏全宽块用 `span` |
| `b{块序号}` | 0 起 | 该块在整份文档中的稳定序号（按提取顺序分配，同一输入恒定） |

示例：`p3.c2.b17` 表示第 3 页右栏的第 17 个文本块。

每个块同时携带 `bbox`（`[x0, top, x1, bottom]`，PDF 点坐标）与 `page`，
支持按像素级位置复核；`section`（标题路径）与 `paragraph` 为可选补充定位。

## 2. 逐字证据（quote）规则

1. `quote` 必须是材料中的**逐字片段**，与原文一字不差；不得改写、补字或删字。
2. 一处结论可对应多条 quote；多条 quote 分别保留各自 locator，不拼接成伪原文。
3. 原文含连字符断行、空格异常或乱码时，quote 保留原样，并在 `limitations` 标注。
4. OCR 来源的 quote 必须带 `source=ocr` 与置信度（若工具提供），不得当作排版文本。
5. 冲突信息**两项都记录**，各带 locator，并在 `uncertainty.conflicts` 标 `source_conflict`，
   不静默择一。

## 3. 证据条目（evidence_map）结构

`result.json` 中 `evidence_map` 以契约字段名为键，值为证据条目；比 `sources`
粒度更细，逐字段回答“这个值从哪句话得出、如何得出”：

```json
{
  "answer": {
    "field": "answer",
    "value": "该字段最终值",
    "status": "reported",
    "locators": ["p1.c1.b2"],
    "quotes": ["原文逐字片段"],
    "derivation": "direct_extract | join | paraphrase | inference",
    "confidence": "high | medium | low",
    "note": ""
  }
}
```

字段说明：

| 键 | 含义 |
|---|---|
| `field` | 契约字段名 |
| `value` | 最终回填值（与 result.json 顶层该字段一致） |
| `status` | 四态：`reported` / `not_reported` / `source_conflict` / `extraction_failed` |
| `locators` / `quotes` | 一一对应的定位符与逐字原文 |
| `derivation` | 值如何由 quote 得出，防止“看起来有依据”的隐性改写 |
| `confidence` | 该结论置信度；`low` 须在 `uncertainty.low_confidence` 登记 |
| `note` | 可选说明（跨页续接、表头归属、公式符号换算等） |

`derivation` 取值：
- `direct_extract`：直接照录（标题、作者、页码、题注）；
- `join`：多块按版面顺序拼接（跨栏段落、跨页续表）；
- `paraphrase`：对原文的概括，必须给出支撑 quote 并标为概括；
- `inference`：由材料推断，必须在 `note` 写清推断依据与不确定性。

## 4. 字段状态四态与不确定性

| status | 含义 | 落盘位置 |
|---|---|---|
| `reported` | 有材料支撑，已回填并附证据 | 顶层字段 + evidence_map |
| `not_reported` | 材料未报告 | 顶层字段置 `null`/`[]`，`uncertainty.not_reported` 登记 |
| `source_conflict` | 两处及以上来源不一致 | 各来源都记录，`uncertainty.conflicts` 登记 |
| `extraction_failed` | 有该内容但版式导致读不出（扫描件、图片表、乱码） | `limitations` 标注并给出人工接管位置 |

## 5. result.json 顶层约定

- 必须含：`case_id`、`status`、契约全部字段（原样键名）、`sources`、
  `evidence_map`、`uncertainty`、`pending_human`、`change_log`。
- 系统保留键：`case_id`、`status`、`sources`、`evidence_map`、`uncertainty`、
  `pending_human`、`change_log`、`errors`、`degradations`、`limitations`、
  `runtime`、`output_contract`、`outputs`。
- 契约字段与系统键同名时，契约原值存入 `contract_field_conflicts`，不覆盖系统语义。
- `status` 取值：`ok | partial | insufficient_evidence | input_error`，如实标注。
- 可编辑产物（`full_text.md`、`structure.json`、`report.md`）路径登记到 `outputs`。
