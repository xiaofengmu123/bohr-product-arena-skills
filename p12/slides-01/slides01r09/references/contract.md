# slides-01 契约与数据结构

## 1. 发现阶段（inspect / scaffold）

- `case.json` 的 `output_contract` 可能是 dict（键→类型/说明）、list（字段名）或缺失；`discover_contract`
  三者都处理，缺省回退到七字段信封。
- `scaffold` 把每个契约键填为合法空值：`str`→`null`、`list`→`[]`、`dict`→`{}`，同时写全信封字段。
- 材料清单字段：`path / bytes / kind / skipped`；`kind ∈ pdf|template|image|text|office|other`。

## 2. draft.json（Agent 真实阅读后撰写，脚本只校验）

```json
{
  "title": "汇报标题",
  "audience": "听众",
  "narrative": ["problem", "method", "result", "discussion", "conclusion"],
  "slides": [
    {
      "index": 3,
      "role": "result",
      "claim": "一句话主张（含数字+单位）",
      "points": ["要点1", "要点2"],
      "figure_refs": ["Fig. 2"],
      "numeric_inference": false,
      "evidence": [
        {
          "source_id": "materials/paper.pdf",
          "locator": "p5 §3.2 Fig.2",
          "quote": "逐字原文（含数字与单位，未改写）",
          "kind": "figure",
          "fidelity": "verbatim",
          "uncertain": false,
          "source_conflict": false
        }
      ],
      "speaker_notes": "过渡/强调/补充，不复读正文"
    }
  ]
}
```

- `role ∈ title|problem|method|result|discussion|limitations|conclusion|transition|references`。
- `kind ∈ figure|table|data|formula|schematic|text`；`fidelity ∈ verbatim|paraphrase|numeric_inference|inference`。
- 内容页（非 title/transition/references）每条结论 ≥1 条 evidence，每条 evidence 必含非空
  `source_id / locator / quote`。

## 3. result.json 信封

```json
{
  "case_id": "...",
  "status": "ok|partial|insufficient_evidence|input_error",
  "<output_contract 全部键>": "...",
  "sources": [],
  "uncertainty": [],
  "pending_human": [],
  "errors": [],
  "degradations": [],
  "evidence_map": [
    {"page_id": 3, "role": "result", "claim": "...", "numeric_inference": false, "evidence": []}
  ],
  "change_log": [{"at": 1700000000, "action": "finalize"}],
  "runtime": {"started_at": 1700000000, "updated_at": 1700000123}
}
```

## 4. 状态判定（诚实优先）

- `ok`：draft 有 slides、pptx 与 pdf 均落盘、无未解决 `pending_human`。
- `partial`：有合法骨架与部分产物，但仍有缺口。
- `insufficient_evidence`：材料不足，无法组织完整主线。
- `input_error`：case.json 坏/缺失且无法继续。

## 5. 确定性

- 文件遍历、PPTS 部件写入顺序均排序；无随机种子、无时间序依赖（仅 envelope 时间戳）。
- 同一输入两次运行应产出同一版式与同一结构（时间戳除外）。

## 6. 数值一致性

- claim 内 `数字+单位` 必须逐字出现在至少一条 quote 中，否则 `numeric_inference=true`。
- 校验器用 `-?\d+(\.\d+)?\s*(%|单位)` 启发式比对，命中失败给 warning（不阻塞 build，但要求显式处理）。
