# 中间表示规范与版面分析方法

本文档规定本 Skill 的中间产物 schema 与确定性版面分析算法，供复用、复核与二次开发。

## 1. 设计原则

1. **先落盘、后增量**：阶段 0 写合法骨架，后续只做增量合并，任何异常不留下空产物。
2. **确定性**：无随机成分；`SKILL_FAKE_TIME` 环境变量注入假时钟时，重跑字节级一致。
3. **可复核**：结构元素与字段结论都带 locator，quote 一律取提取层逐字原文。
4. **与后端解耦**：本 Skill 不直接解析 PDF 二进制（标准库无 PDF 解析器），消费统一块格式，故可在不同 Harness/PDF 后端间复用。

## 2. 统一块格式 `work/blocks.jsonl`

每行一个 JSON 对象（一个文本块）：

```json
{"page": 1, "x0": 72.0, "top": 60.0, "x1": 540.0, "bottom": 80.0,
 "text": "Title of paper", "source": "pdf-text"}
```

- `source`：`pdf-text`（文字层）| `ocr`（扫描件识别）| `plain-text`（无坐标降级）。
- `scripts/main.py import-blocks --file <harness.json>` 可归一化多种 Harness 输出形状：
  `{page, x0/top/x1/bottom, text}`、`{page, bbox:[...], text}`、`{page, x/y/w/h, text}`、
  `{page, left/top/right/bottom, text}`、`{pages:[{page, blocks:[...]}]}` 等。
- `import-text --file <txt>` 把无坐标纯文本降级为线性行，页码由 `\f` 或 `--- page N ---` 推断。

## 3. 版面分析算法（确定性）

### 3.1 页几何与跨栏判定

- 页宽 = 该文档所有块 `x1` 最大值，页高 = 所有块 `bottom` 最大值。
- 跨栏元素：块宽 ≥ 0.55 × 页宽。
- 双栏判定：对非跨栏块取 `x0` 直方图（24 bin），在中部 60% 区间找低于峰值 15% 的谷底 bin 作为 gutter；谷底两侧均有块才判为双栏（否则单栏）。

### 3.2 阅读顺序

- 单栏：按 `(top, x0)` 排序。
- 双栏：跨栏元素按 `top` 排序；相邻两个跨栏元素之间，左栏（`x0 ≤ gutter_left`）自上而下、再右栏（`x0 ≥ gutter_right`）自上而下；首个跨栏元素之前的左右栏内容同样左→右。
- locator 规则：`p<页>.<zone>.b<序号>`，zone 取 `w`（跨栏）、`c1`（左栏）、`c2`（右栏）、`h`（页眉）、`f`（页脚）。

### 3.3 页眉页脚分离

三条件之一即分离（并保留于 `document_model.meta`，不混入正文）：
1. 贴边：`top ≤ 0.05×页高` 或 `bottom ≥ 0.95×页高`，且文本短（≤120 字符）；
2. 跨页重复：宽松区（`top ≤ 0.10`/`bottom ≥ 0.90`）内同一规范化文本在 ≥2 页出现；
3. 页码：纯数字或罗马数字。

## 4. 结构化中间表示

### 4.1 `work/plan.json`（阶段 0）

由 `output_contract` 逐字段展开的执行计划：

```json
{"schema_version": "2.0.0", "case_id": "...",
 "contract_fields": ["answer", "..."],
 "fields": [{"field": "answer", "required": true, "sources": ["full_text", "document_model", "evidence_map"],
             "evidence": {"locator": true, "quote": true}, "status": "pending"}],
 "material_summary": {"pdfs": ["paper.pdf"], "has_pdf": true},
 "budget": {"total_seconds": 900, "model_requests": 64, "skeleton_before_seconds": 180},
 "evidence_policy": {"conflict_policy": "record_both_as_source_conflict",
                     "missing_policy": "not_reported_no_fabrication"}}
```

### 4.2 `/app/output/document_model.json`（阶段 1）

结构模型，含 `meta`（标题候选/页眉/页脚/页码）、`sections`（层级+locator）、`tables`（`grid` 行列网格、`header_rows`、`merges`、`confidence`、`needs_review`）、`figures`（题注+区域）、`equations`（`raw`+`normalized`+编号）、`references`、`layout`（每页栏位与块数）。

表格重建为坐标网格法：按 `top` 重叠聚类行、按 `x0` 聚类列；块宽跨多列记 `merges`；存在空单元格或行内列数不一致时标 `needs_review=true`、`confidence=medium`。

### 4.3 `/app/output/figure_model.json`（阶段 1 派生）

图表/表格子集，供下游图表任务直接消费；图表按结构元素识别，不推断科学含义。

### 4.4 `work/ordered_blocks.jsonl`（阶段 1）

带 locator 的有序块（正文 + 页眉页脚），是 finalize 取逐字 quote 的依据。

### 4.5 `/app/output/evidence_map.json` 与 `work/fields.json`

Agent 写 `fields.json` 时只给 locator（可选 quote）；脚本按 locator 从 `ordered_blocks.jsonl` 取逐字原文。若 Agent 给的 quote 与提取层不一致，记 `quote_mismatch_prefer_extracted` 并以提取层为准。

## 5. 结果 schema `/app/output/result.json`

```json
{"case_id": "...", "status": "partial",
 "<contract_field_1>": null, "<contract_field_2>": "value",
 "field_status": {"<contract_field_1>": "not_reported", "<contract_field_2>": "reported"},
 "sources": [{"field": "<contract_field_2>", "locator": "p3.c1.b5",
              "quote": "逐字原文", "type": "text", "confidence": "high"}],
 "uncertainty": {"not_reported": ["<contract_field_1>"], "conflicts": [], "low_confidence": []},
 "pending_human": [], "change_log": [{"t": "...", "step": "bootstrap", "event": "skeleton_written"}],
 "errors": [], "degradations": [], "limitations": [],
 "runtime": {"schema_version": "2.0.0", "started_at": "...", "finished_at": "..."},
 "artifacts": {"full_text": "full_text.md", "document_model": "document_model.json",
               "figure_model": "figure_model.json", "evidence_map": "evidence_map.json", "report": "report.md"}}
```

状态汇总规则：全部字段 `reported` → `ok`；部分 `reported` → `partial`；含冲突/提取失败但无报告值 → `partial`；无报告值 → `insufficient_evidence`。

## 6. 公式与特殊字符保真

- 保留提取层 Unicode（希腊字母、上下标、运算符）；`normalized` 字段仅做保守 mojibake 映射（如 `Î±→α`、`Â°→°`），替换明细记入 `document_model.normalizations`。
- quote 始终取 `raw`，不用 `normalized`，保证逐字。
