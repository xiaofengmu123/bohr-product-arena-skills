# 结构化中间表示（Intermediate Representations）

本包的核心理念：模型每步产出**机器可读、可被下一步直接消费、可被脚本确定性复核**的中间产物，而不是只写散文笔记。全部位于 `/app/work/`，`finalize` 会读取并组装，同时复制到 `/app/output/` 供复核。

## 1. `plan.json` — 问题拆解 + 检索计划（合并了 decomposition 与 search_plan）

```json
{
  "schema_version": "1.0",
  "research_question": "研究问题原句",
  "facets": {"population": null, "mechanism": null, "method": null,
             "time_range": null, "comparison": null, "evidence_requirement": null},
  "subquestions": [
    {"id": "SQ1", "text": "可独立检索的子问题", "facet": "mechanism",
     "dependencies": [], "status": "pending|done|blocked",
     "search_actions": [
       {"id": "A1", "tool": "search|fetch|pdf_parse|table_extract",
        "query": "检索式", "source_scope": "来源范围（如已给材料/期刊/预印本）",
        "stop_conditions": ["停止条件1", "停止条件2"]}
     ]}
  ],
  "dependencies": [{"from": "SQ1", "to": "SQ2", "type": "evidence_feed|constraint"}],
  "stop_policy": "……"
}
```

规则：

- 每个 `subquestion` 必须含 `facet`（研究对象/机制/方法/时间范围/比较关系/证据要求之一）。
- `dependencies` 显式标注前置关系：`evidence_feed`（前一个子问题的证据喂给下一个）或 `constraint`（结果约束后一个）。
- `search_actions` 的 `source_scope` 与 `stop_conditions` 必须写具体，不能是“查文献”。

## 2. `figure_model.json` — 图/表的结构化抽取

```json
{
  "schema_version": "1.0",
  "figures": [
    {"id": "F1", "source": "materials/a.pdf", "locator": {"unit_type": "figure", "unit_id": "Fig 2"},
     "caption": "图题", "extracted_claims": ["可验证的观察/数值"]}
  ],
  "tables": [
    {"id": "T1", "source": "materials/a.pdf", "locator": {"unit_type": "table", "unit_id": "Table 1"},
     "caption": "表题", "header": ["列1", "列2"], "rows": [["r1c1", "r1c2"]]}
  ],
  "extractions": [
    {"id": "X1", "kind": "number|phrase", "source": "materials/a.pdf",
     "locator": {"unit_type": "para", "unit_id": "p3"},
     "value": "20%", "unit": "percent", "note": "归因上下文"}
  ]
}
```

- 图/表里的每个数值结论都要能回指 `source + locator`；数值必须逐字取自材料，不允许把像素当作实测值。
- PDF 无文本层时，该条写入 `extractions` 的 `note="extraction_failed"` 并列入 `result.json` 的 `degradations`。

## 3. `evidence_cards.jsonl` — 追加式证据卡（一行一条）

每行一个 JSON 对象，字段与 `result.json` 的 `evidence_matrix` 行一致：

```json
{"id":"E1","subquestion":"SQ1","source":"materials/a.pdf",
 "locator":{"unit_type":"page","unit_id":"p3 §2.2"},
 "quote":"……逐字引用……","claim":"该证据支持的论断",
 "judgment":"supports|partial|unsupported|conflicts|extraction_failed",
 "reason":"理由","conclusion_ids":["C1"]}
```

- **逐字硬要求**：`quote` 必须能在 `source` 指到的那份材料里按字面找到；`selfcheck` 会实际做子串校验。
- 追加写入，禁止删除旧行；重复运行用固定的 `E1..En` id，保证结果确定。

## 4. `trace.jsonl` — 工具调用轨迹（一行一步）

```json
{"step":"P2.1","tool":"search","params":{"query":"……"},
 "result_digest":"命中数/新来源","status":"ok|failed|retried","retries":1,"ts":"……"}
```

- 记录每次检索/抓取/解析的参数、结果摘要与失败重试，使“结论来自哪一步”可被独立复核。

## 5. 由脚本确定性组装

`finalize` 读上述 IR：若 `result.json.evidence_matrix` 为空则从 `evidence_cards.jsonl` 重建；`sources` 由证据卡的 `source` 去重生成；`evidence_map.json` 由脚本从 `result.json` 生成并做逐字回源校验。模型只负责产出 IR 与 payload，不手改最终 JSON。
