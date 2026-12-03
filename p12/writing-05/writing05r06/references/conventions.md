# 约定与 schema（Conventions）

本文件定义中间表示与 result.json 的结构。字段名固定，脚本按此读写；未知键不删不改名。

## 1. 认识论层级（tier）

| tier | 含义 | 证据要求 | 强度取值 |
|-|-|-|-|
| `finding` | 研究实际观察/测得的结果 | 必须 locator+quote | 确定 / 限定成立 |
| `boundary` | 设计边界与适用范围（中性） | 必须 locator+quote | 确定 |
| `negative_result` | 材料报告的阴性/无效结果 | 必须 locator+quote | 确定 |
| `limitation_reported` | 材料明确标注且有依据的限制 | 必须 locator+quote | 确定 |
| `open_question` | 提纲标注待核实/材料未答的问题 | 建议 locator+quote | 待确认 |
| `future_work` | 未来建议 | 建议 locator+quote | 建议 |
| `unsupported_caveat` | 无来源的退让/笼统设防 | 无（应删除或改写） | 未定 |
| `external` | 文献/背景知识 | 必须 locator+quote（材料内引用条目） | 确定 |

quote 无法取得原文字串时写 `[无法解析]`，不得用转述冒充逐字。

## 2. plan.json（写作计划）

```json
{
  "case_id": "C01",
  "outline_points": [
    {
      "id": "op-001",
      "text": "提纲原句（逐字）",
      "source_locator": "outline.md#L3",
      "source_status": "已核实 | 待核实 | 建议 | 限制 | 阴性 | 未知",
      "tier": "finding",
      "rewrite_directive": "保留 | 改写为<有据说法> | 删除",
      "target_section": "发现 | 边界 | 限制 | 未来工作"
    }
  ],
  "rewrite_rules_applied": ["open_question→不得写成缺陷", "..."],
  "notes": []
}
```

`source_status` 取提纲自带的状态标记；没有标记写 `未知`，不得凭猜测补写。

## 3. sentence_model.json（逐句模型，可复核中间表示）

```json
{
  "case_id": "C01",
  "sections": [
    {
      "id": "sec-1",
      "heading": "结果解释",
      "sentences": [
        {
          "id": "s-001",
          "text": "正文句子（干净，无任何标记）",
          "tier": "finding",
          "strength": "确定",
          "source": {"locator": "record.md#L7", "quote": "干预组主要终点改善 12.3%"},
          "derived_from": ["op-001"]
        }
      ]
    }
  ],
  "discarded": [{"id": "op-002", "reason": "unsupported_caveat，材料无来源，已删除"}]
}
```

正文 `discussion.md` 只取每句 `text` 依 section 顺序拼接；`text` 不携带 `[S:]`/`[C:]`。

## 4. material_index.json（材料索引）

```json
{
  "case_id": "C01",
  "generated_at": "ISO8601",
  "files": [
    {"path": "case.json", "kind": "case_input", "bytes": 1234,
     "sha256": "hex", "content": "原文（截断上限 200KB）", "truncated": false}
  ],
  "requirements": {"style": ["…"], "word_range": {"min": 800, "max": 1200, "unit": "字"}},
  "output_contract": ["deliverable"],
  "outline_statuses": [{"file": "outline.md", "marker": "待核实", "snippet": "…"}]
}
```

## 5. result.json（最终契约）

```json
{
  "case_id": "C01",
  "status": "complete",
  "deliverable": "/app/output/discussion.md",
  "<output_contract 其余字段原样保留>": null,
  "sources": [{"claim_id": "s-001", "tier": "finding", "locator": "record.md#L7", "quote": "…"}],
  "uncertainty": [],
  "pending_human": [],
  "change_log": [{"ts": "ISO8601", "step": "init", "note": "骨架落盘"}],
  "errors": [],
  "degradations": [],
  "verification": {"evidence": {}, "check": {}},
  "runtime": {"started_at": "ISO8601", "ended_at": null, "input_hashes": {"case.json": "hex"}}
}
```

- `status` 诚实：有缺项用 `partial`；空输入 `insufficient_evidence`；坏输入 `input_error`；
  脚本异常 `failed`；不得虚标 `complete`。
- `sources` 每条含 claim_id + tier + locator + quote，可由 sentence_model 自动汇总。
- `change_log` 每次改动 append，不覆盖历史；`runtime.input_hashes` 提供复现锚点。
- 输出契约字段若在 case.json 中已定义，必须原样回填全部键，缺失值给 `null`/`[]`。

## 6. 字数统计口径

- 单位 `字`/`字符`/`char`：正文去空白后的字符数（中文优先计 CJK 字符数）。
- 单位 `词`/`word`：按 `\w+` 分词计数。
- 未检测到范围要求时跳过该检查，并在 report 中注明，不臆断。
