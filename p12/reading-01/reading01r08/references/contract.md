# 契约与协议：result.json / blocks.jsonl / 降级码

## 1. result.json 契约

顶层字段（`RESERVED` 之外均为 output_contract 原样字段）：

```json
{
  "case_id": "字符串，来自 case.json 的 case_id/id/armiId",
  "status": "ok | partial | insufficient_evidence | input_error",
  "<contract_field>": "null 或已填值（原样键名）",
  "sources": [{"locator": "p1.c1.b3", "quote": "逐字原文", "page": 1, "kind": "paragraph", "bbox": [x0,top,x1,bottom]}],
  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
  "pending_human": [],
  "errors": [], "degradations": [], "limitations": [],
  "artifacts": {"full_text": "full_text.md", "structure": "structure.json", "evidence_map": "evidence_map.json", "report": "report.md"},
  "runtime": {"started_at": "...", "budget_seconds": 900, "budget_requests": 64, "budget_tokens_per_response": 16384},
  "change_log": [{"t": "ISO", "stage": "bootstrap", "note": "..."}]
}
```

约定：
- 契约字段平铺顶层；若某契约键与保留键同名，跳过顶层冲突并在 `degradations` 说明，不静默改名。
- `status` 只反映整体完成度；单字段四态见下。
- 时间戳只写入 `runtime`/`change_log`，解析正文（full_text/structure/evidence_map）无随机成分，重复运行一致。

## 2. 字段状态四态

| 状态 | 含义 | 写入位置 |
|-|-|-|
| reported | 有证据的结论，`sources` 含 locator+quote | contract 字段值 |
| not_reported | 材料未报告，不编造 | `uncertainty.not_reported` |
| source_conflict | 两处来源不一致，两者都记录 | `uncertainty.conflicts`（并各自进 `sources`） |
| extraction_failed | 提取失败（扫描/加密/乱码） | `uncertainty.low_confidence` 或 `limitations` |

## 3. blocks.jsonl 协议

每行一个 JSON 对象，坐标 PDF pt，原点左上：

```json
{"page": 1, "x0": 40.0, "top": 30.0, "x1": 200.0, "bottom": 44.0,
 "text": "原文字符串", "source": "text"}
```

- `source` 取值 `text`（pdf-text-tool）或 `ocr`（pdf-render-tool + ocr-tool）。
- 坏行/坏坐标由 `core_impl.load_blocks` 收集进 `errors`，不中断。
- 无语文字层或 OCR 结果同样写 blocks.jsonl，`source=ocr` 会保留到每个段落的 `source` 字段，便于人工复核 OCR 错字。

## 4. patch 协议（阶段 2 增量填值）

`/app/work/patch_N.json` 为增量补丁，`main.py apply --patch` 合并：

```json
{"status": "ok", "answer": "结论文本", "notes": null,
 "sources": [{"locator": "p1.c1.b3", "quote": "..."}],
 "uncertainty": {"not_reported": ["字段X"]},
 "pending_human": ["页脚手写批注需人工确认"],
 "log_note": "本次改动说明"}
```

- 契约字段只增改不删；`sources`/`pending_human`/`uncertainty` 增量追加。
- `status` 必须是四个合法值之一，否则忽略并保留原值。

## 5. 降级码（写入 limitations）

| 码 | 场景 | 处置 |
|-|-|-|
| encrypted | 加密 PDF | 记录，不尝试猜测，标 pending_human |
| scanned | 无文字层扫描件 | 走 OCR 通道，`source=ocr`；OCR 不可用则标 missing_software |
| image_table | 图片型表格 | 保留题注定位，标 low_confidence，不重建单元格 |
| garbled_font | 乱码字体 | 保留原始提取，标 low_confidence，不猜测替换 |
| missing_software | OCR/渲染工具不可用 | 用 pdf-text-tool 可用部分，status=partial |
| oversized | 单文件 >2MB | 跳过并记录，不读入内存 |
| bad_json | case.json 坏 JSON | 记 errors，按缺省契约继续 |
