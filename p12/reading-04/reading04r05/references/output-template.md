# sci-multidoc-compare · 最小调用示例与结果模板

> 本文件全部内容为**合成示意**，用于说明接口与完整流程，不冒充任何正式案例结果。

## 1. 最小调用示例

假设 `/input/` 下为：

```text
/input/case.json                  {"case_id":"c-1","output_contract":{"answer":null,"comparison_table":[]}}
/input/task.md                    本次案例任务说明
/input/comparison-workorder.json  {"workorder_id":"c-1","output_contract":{"answer":null,"comparison_table":[]},
                                    "documents":[{"source_document_id":"paper-A","file":"a.pdf"},
                                                 {"source_document_id":"paper-B","file":"b.pdf"}]}
/input/a.pdf                      论文 A（真实 PDF）
/input/b.pdf                      论文 B（真实 PDF）
```

调用（阶段 0，前 3 分钟内）：

```bash
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
# -> /app/output/result.json 骨架 + /app/work/manifest.json
```

阶段 1–2 由 Agent 用 pdf-text-tool 逐篇提取，按 `references/comparison-schema.md` 建字典、填矩阵、写证据，每次落盘前给 `change_log` 追加一条。阶段 3 定稿：

```bash
python3 -B scripts/verify.py --input /input --output /app/output/result.json
# 退出码 0 表示通过；非 0 则按提示修复后重跑
```

## 2. result.json 完整结构（示意）

```json
{
  "case_id": "c-1",
  "status": "ok",
  "answer": "两篇论文在 metric 口径上不可直接比较：A 报 accuracy(%)，B 报 AUC。",
  "comparison_table": [
    {"field": "metric", "paper-A": {"value": 92.3, "unit": "%"},
     "paper-B": {"value": 0.87, "unit": "AUC"}}
  ],
  "comparison_matrix": {
    "schema_version": "1.0",
    "field_dictionary": {"object": "研究对象", "data": "数据", "method": "方法",
                          "condition": "条件", "metric": "指标", "conclusion": "结论",
                          "limitation": "局限"},
    "rows": [
      {"source_document_id": "paper-A",
       "fields": {"metric": {"value": 92.3, "unit": "%", "evidence": [{"paragraph_id": "p4.b2", "locator": "p4", "quote": "92.3% accuracy"}]}}},
      {"source_document_id": "paper-B",
       "fields": {"metric": {"value": 0.87, "unit": "AUC", "evidence": [{"paragraph_id": "p5.b1", "locator": "p5", "quote": "AUC of 0.87"}]}}}
    ],
    "comparability": {
      "gate": [
        {"dimension": "task", "pass": true, "note": "同一任务"},
        {"dimension": "metric", "pass": false, "note": "A 为 accuracy，B 为 AUC，口径不同"},
        {"dimension": "units", "pass": false, "note": "% vs AUC"},
        {"dimension": "material", "pass": true, "note": "同一材料"},
        {"dimension": "pollutant", "pass": true, "note": "同一目标物"},
        {"dimension": "budget", "pass": true, "note": "同量级"}
      ],
      "comparable_subsets": [],
      "non_comparable": ["metric"]
    }
  },
  "synthesis": {
    "judgment": "partially_consistent",
    "conflicts": [
      {"field": "metric", "docs": ["paper-A", "paper-B"], "attribution": "metric",
       "explanation": "A 报 accuracy(%)，B 报 AUC，口径不同，不合并"}
    ]
  },
  "sources": [
    {"source_document_id": "paper-A", "paragraph_id": "p4.b2", "locator": "p4", "quote": "92.3% accuracy", "page": 4, "type": "text"},
    {"source_document_id": "paper-B", "paragraph_id": "p5.b1", "locator": "p5", "quote": "AUC of 0.87", "page": 5, "type": "text"}
  ],
  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
  "pending_human": [],
  "change_log": [
    {"seq": 1, "ts": "T0", "event": "bootstrap", "detail": "skeleton"},
    {"seq": 2, "ts": "T1", "event": "extract", "detail": "逐篇提取完成"},
    {"seq": 3, "ts": "T2", "event": "align", "detail": "字段对齐与闸门判定"},
    {"seq": 4, "ts": "T3", "event": "finalize", "detail": "verify 通过"}
  ],
  "errors": [],
  "degradations": [],
  "limitations": [],
  "runtime": {"started_at": "T0", "finished_at": "T3"}
}
```

要点：`answer`、`comparison_table` 等 contract 字段与 `case.json` 的 `output_contract` 键名逐一对齐；每个取值都带 `source_document_id` + `locator` + 逐字 `quote`；冲突不合并、记录归因；`change_log.seq` 单调递增。
