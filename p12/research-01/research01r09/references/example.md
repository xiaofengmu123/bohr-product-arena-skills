# 最小调用示例（示意，非正式案例结果）

以下输入与输出均为**示意**，用于说明接口与完整使用流程，不代表任何正式测试案例或真实分数。

## 输入

`/input/case.json`：

```json
{"case_id": "DEMO-001",
 "output_contract": {"research_product": {"type": "synthesis"}, "evidence_matrix": []}}
```

`/input/task.md`：

```markdown
# 示例任务
综合以下材料，判断"药物 A 是否降低死亡率"，并说明证据边界。
```

`/input/materials/a.md`：

```text
Drug A reduces mortality by 30% in the trial cohort.
Long-term safety data are not reported.
```

## 调用流程

```bash
cd /skills/weekly-skill
python3 -B scripts/main.py skeleton              # 0–3 min 内先落盘 partial
python3 -B scripts/main.py discover              # 核对输入清单
# Agent 写入 /app/work/decomposition.json、search_plan.json、evidence_cards.jsonl、tool_calls.jsonl、synthesis.json
python3 -B scripts/main.py finalize              # 确定性组装
python3 -B scripts/main.py selfcheck             # 校验 + 六点清单
python3 -B scripts/selftest.py                   # 三场景烟雾测试
```

## 示意输出（节选，已标明为示例）

`/app/output/result.json`：

```json
{
  "case_id": "DEMO-001",
  "status": "partial",
  "research_product": {
    "type": "synthesis",
    "question": "药物 A 是否降低死亡率？",
    "summary": "现有材料支持 A 降低死亡率，但安全性数据缺失。",
    "conclusions": [
      {"id": "C1", "text": "A 降低死亡率 30%。", "evidence_ids": ["E1"], "strength": "established"}
    ]
  },
  "evidence_matrix": [
    {"id": "E1", "subquestion": "SQ1", "source": "materials/a.md",
     "locator": {"unit_type": "para", "unit_id": "p1"},
     "quote": "Drug A reduces mortality by 30% in the trial cohort.",
     "claim": "A 降低死亡率", "judgment": "supports",
     "reason": "材料逐字片段", "conclusion_ids": ["C1"]}
  ],
  "uncertainty": {"conflicts": [], "biases": [], "gaps": ["无长期安全性数据"], "undetermined": []},
  "sources": [{"path": "materials/a.md"}],
  "change_log": [{"ts": "…", "action": "skeleton", "detail": "…"}],
  "pending_human": ["补充安全性材料"],
  "limitations": [],
  "errors": [],
  "degradations": [],
  "runtime_seconds": 0
}
```

说明：`status=partial` 表示已完成证据综合但仍有缺口；缺口写在 `uncertainty.gaps` 与 `pending_human`，不越界下结论。
