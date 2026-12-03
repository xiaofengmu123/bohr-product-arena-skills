# 证据与不确定性字段规范（evidence-contract）

本文件定义 `result.json` 中证据、来源与不确定性的精确语义，供 Agent 逐字段填写时对照。
目标：**每个关键结论可复核；无法判断不被写成事实；缺数据显式记录，不编造。**

## 1. 五层字段状态

| 状态 | 契约字段取值 | 记录位置 | 判定依据 |
|---|---|---|---|
| `reported` | 正常填值 | `sources` | 有 locator + 逐字 quote，confidence ≥ 0.8 |
| `not_reported` | `null` 或 `"not_reported"` | `uncertainty.not_reported` | 材料确无此项 |
| `source_conflict` | 填值并保留双方 | `uncertainty.conflicts` | 两个来源不一致 |
| `low_confidence` | 填值并降置信 | `uncertainty.low_confidence` | 证据弱（OCR 错字/推测结构），confidence < 0.8 |
| `extraction_failed` | `null` | `uncertainty.extraction_failed` + `limitations` | 结构无法恢复（图片表格、乱码字体等） |

规则：一个字段在 `status=ok` 时若仍为 `null`，必须能在这五态里找到依据，否则
`verify.py` 判为「未填字段」错误。**不得用示例值、模板值或记忆补造。**

## 2. sources 项结构

```json
{
  "locator": "p3.col2.b12",
  "quote": "逐字原文片段（与材料完全一致，不改字）",
  "page": 3,
  "type": "paragraph | heading | table | formula | caption | reference | header | footer",
  "method": "native_text | ocr | inferred",
  "confidence": 0.9
}
```

- `locator` 必须 `p<页>` 开头；`col0/col1` 为左右栏，`colfw` 为跨栏块，`hdr/ftr/pn` 为页眉/页脚/页码。
- `quote` 必须逐字取自材料；不得缩写、转写或「大意如此」。OCR 结果同样保留 OCR 原文并标 `method=ocr`。
- `confidence` 范围 0–1；`native_text` 基准 0.9，`ocr` 基准 0.7，`inferred` 基准 0.6。

## 3. uncertainty 结构

```json
{
  "not_reported": [{"field": "answer", "detail": "材料未报告该项"}],
  "conflicts": [{"field": "answer", "a": {"locator": "...", "quote": "..."},
                 "b": {"locator": "...", "quote": "..."}, "resolution": "保留双方"}],
  "low_confidence": [{"field": "answer", "locator": "...", "quote": "...",
                      "reason": "ocr_char_uncertain", "confidence": 0.7}],
  "extraction_failed": [{"field": "answer", "locator": "p5.t1",
                         "failure_mode": "image_table"}]
}
```

- 冲突**不静默择一**：双方 locator+quote 都记录；若确需给主值，在 `resolution` 写明取舍理由。
- 低置信要写明 `reason`，如 `ocr_char_uncertain` / `inferred_structure` / `garbled_font` / `truncated`。

## 4. limitations 结构化键

`limitations` 是「降级显式化」的第一落点，能测出哪种写哪种，测不出不写：

| 键 | 含义 | 必填子字段 |
|---|---|---|
| `encrypted` | 加密 PDF | `detected`、`pages`/`detail`、`handoff` |
| `scanned` | 无文字层扫描件 | `detected`、`pages`、`handoff` |
| `image_table` | 图片型表格 | `detected`、`items`、`handoff` |
| `garbled_font` | 乱码字体 | `detected`、`pages`、`handoff` |
| `missing_software` | 缺软件（如 OCR） | `detected`、`detail` |
| `skipped_files` | 超限/无法读取文件 | `detected`、`items` |
| `truncated` | 文本被截断 | `detected`、`pages` |

`handoff` 写明人工接管位置（页/区块），使异常「原因清楚、可接管」。

## 5. pending_human

需要人工复核的清单，每项给 `locator` + `reason`。典型：公式上下标存疑、合并单元格归属、
OCR 置信过低、源冲突需人工裁决。

## 6. 诚实底线

- 缺数据写 `not_reported`，缺软件写 `missing_software`，读不出写 `extraction_failed`。
- 不伪造运行记录：`runtime` 只写真实执行的阶段与起止时间，不写未发生的过程。
- 不编造 benchmark 分数、DOI、数值；没有来源的结论不写。
