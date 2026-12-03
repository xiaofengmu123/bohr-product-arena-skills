# result.json / evidence_map 结构与契约规则

本文件是数据契约的权威说明。`scripts/main.py` 的 `skeleton`、`merge`、`finalize`、
`selfcheck` 四个子命令据此组装与校验；模型只负责产出“内容”，确定性组装交给脚本。

## 1. result.json（主产物，写到 /app/output/result.json）

```json
{
  "case_id": "…",
  "status": "ok | partial | insufficient_evidence | input_error",
  "research_product": {
    "type": "synthesis | screening | trend | proposal | none",
    "question": "研究问题",
    "summary": "综合结论",
    "conclusions": [
      {"id": "C1", "text": "结论句", "evidence_ids": ["E1"],
       "strength": "established | inferred | conjectural",
       "subquestion_ids": ["SQ1"]}
    ]
  },
  "evidence_matrix": [
    {"id": "E1", "subquestion": "SQ1", "source": "materials/a.pdf",
     "locator": {"unit_type": "page | section | table | para | line", "unit_id": "p3 §2.2"},
     "quote": "逐字引用", "claim": "支持的论断",
     "judgment": "supports | partial | unsupported | conflicts | extraction_failed",
     "reason": "理由", "conclusion_ids": ["C1"]}
  ],
  "uncertainty": {
    "conflicts": [{"id": "X1", "source_a": "…", "source_b": "…",
                    "issue": "…", "resolution": "…"}],
    "biases": [], "gaps": [], "undetermined": []
  },
  "sources": [], "change_log": [], "limitations": [],
  "errors": [], "degradations": [], "pending_human": [],
  "runtime_seconds": 0,
  "run_manifest": {"contract_fields": [], "input_fingerprint": "…",
                    "content_sha256": "…", "id_scheme": "…"}
}
```

### 硬性规则

1. **契约回填**：`case.json` 的 `output_contract`（或 `output_schema`/`result_schema`/
   `outputContract`）的全部字段必须原样出现在 result.json，缺值给 `null`/`[]`，
   不改名、不删未知键。缺省时回落到标准研究字段。
2. **强制附加字段**：除契约字段外，`status`、`sources`、`uncertainty`、`change_log`
   必须存在。
3. **证据溯源**：`evidence_matrix` 每行必须带 `locator`（含 `unit_type` 与 `unit_id`）
   与逐字 `quote`；每条结论的 `evidence_ids` 必须命中证据矩阵。
4. **诚实状态**：材料不足给 `insufficient_evidence`，部分完成给 `partial`，
   输入损坏给 `input_error`，不编造结论冒充 `ok`。
5. **确定性**：`run_manifest.content_sha256` 是对“去掉时间戳字段后的投影”做
   sha256；同一输入重复运行该值必须一致。证据/结论 id 由
   `sha256(source + locator + quote)` 前缀稳定生成，与添加顺序无关。

## 2. evidence_map.json（细粒度索引）

```json
{
  "schema": "evidence_map v3",
  "conclusions":  [{"id": "C1", "text": "…", "strength": "…", "evidence_ids": ["E1"]}],
  "subquestions": {"SQ1": ["E1"]},
  "sources":      {"materials/a.pdf": ["E1"]},
  "quote_integrity": {"verified": ["E1"], "failed": [], "unverifiable": [], "checks": []},
  "unlinked_evidence": [], "unlinked_conclusions": []
}
```

`quote_integrity.checks` 逐条记录每条 quote 是否在源文件文本中逐字命中：
`verified`（命中）/ `failed`（源可读但未命中）/ `unverifiable`（PDF 无文本层、
文件缺失或不支持格式）。`unverifiable` 的证据必须同时把
`judgment` 标为 `extraction_failed` 或把结论强度降为 `inferred`/`conjectural`。

## 3. work 目录中间产物（模型产出，脚本确定性组装）

| 文件 | 内容 |
|-|-|
| `decomposition.md` | 子问题 SQ1..SQn + 依赖边 + 可并行关系 |
| `search_plan.md` | 检索顺序、来源范围、停止条件 |
| `evidence_cards.jsonl` | 逐条证据卡（locator + quote），供 merge 前人工/自动核对 |
| `tool_calls.jsonl` | 每次 search/fetch/PDF/table 调用的参数、返回摘要、失败重试 |
| `payload.json` | 合并进 result.json 的内容块（research_product/evidence_matrix/uncertainty/sources） |
| `run_state.json` | case_id、contract、输入清单、started_at |

`finalize` 会把前四个文件复制进 `/app/output/`，保证可复核。

## 4. 强度与判断用词（不得越界）

- 结论强度：`established`（多源一致且证据充分）/ `inferred`（由材料合理推断）/
  `conjectural`（单薄或间接）。只用材料内的证据作支持判定，不判定文献真伪。
- 证据判断：`supports` / `partial` / `unsupported` / `conflicts` / `extraction_failed`。
- 冲突无法裁定时并列记录并标 `undetermined`，不强行取一方。
