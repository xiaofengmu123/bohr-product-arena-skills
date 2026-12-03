# 输出契约与中间表示（IR）规范

本文是 `sci-pdf-ir-parser` 的精确字段规范，供复核者、复用者与后续 Agent 使用。所有 JSON 均为 UTF-8、无 BOM、`ensure_ascii=false`。

## 1. result.json（硬性必需）

```json
{
  "case_id": "string | null",
  "status": "ok | partial | insufficient_evidence | input_error",
  "<output_contract 字段>": "任意值，缺值给 null 或 []",
  "sources": [
    {
      "field": "证据所属契约字段",
      "locator": "如 p3.b12 或 p3.col2.b12",
      "quote": "逐字原文",
      "page": 3,
      "type": "paragraph|table_cell|formula|caption|heading|reference|footnote",
      "quote_verified": true,
      "source_conflict": false
    }
  ],
  "uncertainty": {
    "not_reported": ["字段名"],
    "conflicts": [{"field":"", "locator":"", "quote":""}],
    "low_confidence": [{"field":"", "locator":"", "reason":""}]
  },
  "pending_human": [{"location":"", "reason":""}],
  "change_log": [{"at":"", "stage":"", "action":"", "detail":""}],
  "errors": [], "degradations": [], "limitations": [],
  "runtime": {"schema_version":"", "python":"", "budget_seconds":900,
              "budget_requests":64, "response_tokens":16384}
}
```

### 状态机

| status | 触发条件 |
|---|---|
| `ok` | 全部契约字段已填，且无低置信/未逐字命中 |
| `partial` | 至少一个契约字段已填；或字段缺失/未命中部分存在 |
| `insufficient_evidence` | 无材料（无 PDF/图片/文本），或契约字段全空 |
| `input_error` | case.json 坏 JSON（`case_json_bad`） |

- `case_json_missing` + 有材料 → `partial`（按默认契约 `answer` 处理）。
- `case_json_missing` + 无材料 → `insufficient_evidence`。

### 证据回查规则（核得回）

`assemble_fields` 把每条 `quote` 去掉所有空白后，与 `document.full_text` 去空白后的文本做子串匹配：

- 命中 → `quote_verified=true`；
- 未命中 → `quote_verified=false`，写入 `uncertainty.low_confidence`（reason=`quote_not_verbatim_in_extracted_text`），并在 source 加 `note`。

任何 `source_conflict=true` 的证据同时进入 `uncertainty.conflicts`，且**两个冲突来源都保留**，不静默择一。

## 2. work/document.json（canonical IR，版本化）

```json
{
  "schema_version": "1.0.0",
  "ordered_blocks": [
    {"locator":"p1.b0", "page":1, "x0":0, "top":0, "x1":0, "bottom":0,
     "kind":"heading|paragraph|formula|caption_figure|caption_table|reference|footnote|empty",
     "confidence":"high|medium", "quote":"逐字原文"}
  ],
  "structure": {
    "schema_version": "1.0.0",
    "sections": [{"title":"", "level":1, "locator":"", "page":1, "children":[]}],
    "figures": [], "table_captions": [], "formulas": [],
    "footnotes": [], "references": [], "table_hints": [],
    "header_footer": [{"page":1, "zone":"header|footer", "locator":"", "quote":""}],
    "page_meta": {"1": {"width":0, "height":0, "n_blocks":0, "n_body":0}},
    "statistics": {"n_blocks":0, "n_sections":0, "n_figures":0, "n_tables":0,
                   "n_formulas":0, "n_references":0, "median_line_height":0}
  },
  "page_meta": {},
  "full_text": "按阅读顺序拼接的正文（页眉页脚另列附录）",
  "degradations": []
}
```

## 3. work/fields.json（模型填写的契约值 + evidence）

```json
{
  "case_id": "string",
  "fields": {"<契约字段>": "值"},
  "evidence": {
    "<契约字段>": [
      {"locator":"", "quote":"", "page":1, "type":"", "source_conflict":false}
    ]
  }
}
```

脚本**不替模型作答**：模型负责理解 task.md 与材料，把值与证据写入 `fields.json`，`assemble` 阶段负责装配与逐字回查。

## 4. work/blocks.jsonl（Harness 提取的坐标块）

每行一个 JSON 对象，键 `page/x0/top/x1/bottom/text`；兼容 pdf-text-tool 可能给出的 `x/y/w/h` 别名（见 `core_impl.normalize_block`）。坏行跳过并记入 errors。

## 5. 可编辑产物

- `full_text.md`：正文按阅读顺序，每行以 `[页码]` 前缀；页眉页脚单列 `## 页眉页脚` 附录。
- `structure.json`：章节树/图注/表注/公式/脚注/参考文献/页眉页脚/页码元信息。
- `report.md` / `report.json`：自检摘要（硬性问题 + 软提醒 + 未报告/冲突/低置信清单）。

## 6. 确定性保证

- 无随机数；排序键固定（page → column → top → x0）；
- 时间只写入 `change_log.at`，不参与任何排序或装配；
- 同一输入两次运行，`result.json` 除 `change_log` 外逐字节一致（`selftest.py` 的 T6 验证）。
