# 约定与 Schema（Conventions）

本文件定义讨论起草 Skill 的核心概念、证据台账 schema、证据力度→用词阶梯、result.json
schema。正文不内嵌来源标记，所有溯源写入 result.json / material_index.json。

## 1. 四类内容分层（本 Skill 的核心新增）

讨论正文只允许出现四类内容，且各有唯一处置方式：

| class | 含义 | 正文写法 | disposition |
|-|-|-|-|
| `established` | 材料明确支持的**研究事实/发现** | 直接陈述，动词匹配证据力度 | `keep_as_stated` |
| `limit` | 材料报告的**设计边界/阴性结果/真实限制** | 保留为边界，指出它限制哪条结论 | `keep_as_boundary` |
| `unverified` | 提纲中**待核实问题**（如“会不会还有别的因素”） | 写成开放问题或待核事项，**不写成已存在缺陷** | `reframe_as_question` |
| `future` | **未来建议** | 写成“可/建议进一步” | `reframe_as_suggestion` |

> 硬规则：`unverified` 与 `future` 不得伪装成 `limit`（缺陷）；`established` 不得被无据退让
> （“可能只是/或许并不”）拖弱；`limit` 不得被删除或隐藏。三者“发现写清楚、限定有依据、
> 正文能接着用”。

## 2. 证据台账 schema（material_index.json → claims[]）

```json
{
  "claims": [
    {
      "id": "c1",
      "class": "established",
      "layer": "finding",
      "statement": "可读的一句话表述",
      "locator": "case.json#materials.research_records.note3",
      "quote": "材料原文逐字片段",
      "evidence_level": "measured | inferred | speculative",
      "disposition": "keep_as_stated"
    }
  ],
  "conflicts": [], "gaps": []
}
```

- `locator`：指向材料的可复核定位，如 `case.json#outline.item2`、`case.json#records.p3`、
  `materials/notes.md#p4`。quote 必须来自材料原文字串；取不到标 `[无法解析]`，不补写。
- `quote` 不可为空；空则 `ledger` 校验失败。

## 3. 证据力度 → 用词阶梯（对齐 R3 事实与证据力度）

| evidence_level | 典型证据 | 谓语 | 禁止 |
|-|-|-|-|
| measured | 观测值、组间差、样本量、p 值 | 观察到 / 发现 / 显示 / 高于 | 禁止叠床架屋式“可能只是” |
| inferred | 由结果推理 | 提示 / 支持 / 表明 | 禁止写“证明”“证实” |
| speculative | 无直接证据的猜想 | 或许 / 可能是 / 一种可能是 | 必须显式标为猜想，且只一句 |

每处推理只放一条边界；因果、外推、来源不确定、统计不完整、替代解释五类场景才设限。

## 4. 防御性表达分类（审计判定口径）

审计脚本只做“候选定位”，不按词数计分、不自动删除。Agent 逐条填 `agent_class`：

- `necessary_limit`：句义对应台账 `limit` claim（有 locator+quote），保留。
- `reframe_question`：句义对应台账 `unverified` claim，改写为开放问题。
- `reframe_suggestion`：句义对应 `future`，改写为建议。
- `remove_defensive`：无任何台账支撑的退让/自贬（如“结果可能不具普遍性”而材料未报告），删除或改为事实陈述。
- `keep`：其他确需保留处，写明理由。

判定依据是**有无材料支撑**，不是否定词数或删除字数。

## 5. result.json schema

顶层键 = `case_id` + output_contract **全部字段**（原样回填，缺值 `null`/`[]`）+ 固定附加字段：

```json
{
  "case_id": "来自 case.json 的 id/case_id",
  "<output_contract 字段>": "...",
  "status": "complete | partial | insufficient_evidence | input_error",
  "sources": [{"claim_id": "c1", "locator": "...", "quote": "..."}],
  "uncertainty": [{"type": "conflict|gap|unverified", "detail": "..."}],
  "pending_human": [{"type": "defensive_audit", "unresolved_hits": 1, "note": "..."}],
  "errors": [],
  "change_log": [{"ts": "2026-...", "step": "init|draft|audit|merge", "note": "..."}],
  "runtime": {"started_at": "...", "finished_at": "..."}
}
```

- `status` 必须与实际完成度一致：有正文且台账无硬伤才 `complete`；审计候选进 `pending_human`，不阻塞 complete。
- 主正文写 `/app/output/discussion.md`（可编辑 Markdown），正文内**不附来源表/自评表**。

## 6. 输入发现规则

不假设固定键名：`case.json`/`input.json`、`task.md`、`materials/` 都要能识别。坏 JSON/坏编码
返回默认值并记录 `errors`，不崩溃。材料既可能在独立文件，也可能内嵌在 case.json 顶层键中
（研究记录、提纲、文体/范围要求），Agent 按 `case_keys` 摘要定位。
