---
name: sci-pdf-structured-reading
description: 科研文献 PDF 结构化解析 Skill（v2）。以“先落盘骨架、再增量改进”的确定性流程，还原多栏阅读顺序与章节/表格/公式/图表/参考文献结构，并对每个结论回填 locator+逐字 quote；产出 plan.json、document_model.json、figure_model.json、evidence_map.json 等可复核中间表示。适用于科研阅读题中的 PDF 解析、翻译、问答、提取、核验与知识结构化任务。
version: 2.0.0
---

# sci-pdf-structured-reading：科研 PDF 结构化解析

## 1. 角色与何时使用

本 Skill 把一份科研 PDF 解析为**可回到原文证据的结构化结果**：多栏阅读顺序还原、章节层级、表格行列与单元格归属、公式与特殊字符保真、图表题注位置、页眉页脚与脚注分离，并输出可复核的中间表示。适用于阅读题中的解析、翻译、问答、提取、核验与知识结构化。

不适用：无需原文证据的泛化问答；需要理解公式/图表科学含义的推理。图表与公式在本题按**结构元素**识别（位置、编号、结构），不推断其科学含义。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`（案例任务说明）；科研材料（PDF、图片、文本）也在 `/input/` 下，可能在子目录。
- **先扫描发现、后假设**：不假设固定文件名或键名。PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别，文本按扩展名识别；单文件 >2MB 跳过并记录。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；坏 JSON/坏编码要降级而非崩溃；所有未知键不删除、不改名。
- 工作目录 `/app/work`（临时中间产物），最终产物与可编辑产物写 `/app/output/`。
- 脚本一律用相对路径调用（见第 4 节），只依赖 Python 标准库。

## 3. 输出契约与中间表示

### 3.1 硬性产物 `/app/output/result.json`

顶层至少包含：`case_id`（字符串）、`status`（`ok | partial | insufficient_evidence | input_error`）、`output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）、`field_status`（每字段四态：`reported | not_reported | source_conflict | extraction_failed`，另可标 `low_confidence`）、`sources`、`uncertainty`（`not_reported`/`conflicts`/`low_confidence` 三数组）、`pending_human`、`change_log`（每次落盘与改动按时间记录）、`errors`/`degradations`/`limitations`、`runtime`、`artifacts`。

### 3.2 可编辑产物（`/app/output/`）

- `full_text.md`：按阅读顺序的正文，每段前以 `<!-- p3.c1.b5 -->` 注释标注 locator；页眉页脚单独列于文末、不混入正文。
- `document_model.json`：章节层级、表格（含 `grid` 网格与合并单元格）、公式（`raw`+`normalized`+编号）、图表、参考文献、页眉页脚的结构模型。
- `figure_model.json`：从 `document_model` 派生的图表/表格中间表示，供下游图表任务直接消费。
- `evidence_map.json`：每个 `output_contract` 字段 → `{locator, quote, status}` 的证据映射。
- `report.md`：人类可读摘要（字段状态、缺口、限制、待人工项）。

### 3.3 证据溯源（硬要求）

每个关键结论、数值、图元必须能回到材料中的**逐字片段**：`sources` 每项含 `locator`（`p<页>.<zone>.b<序号>`，zone ∈ `w/c1/c2/h/f`）与 `quote`（提取层逐字原文）。**quote 由脚本从提取层按 locator 取回**，Agent 只提供 locator；若 Agent 提供的 quote 与提取层不一致，记 `quote_mismatch_prefer_extracted` 并以提取层为准。冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版合法 `result.json` 骨架（partial），之后只做增量改进；任何中途异常都不许留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 关键动作与输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | `/input` 全部文件 | `python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work` → 写 `result.json` 骨架、`work/plan.json`、`work/manifest.json` |
| 1 提取与版式 | 3–12 min | ≤24 | PDF + 骨架 | 逐页提取文本+坐标块，归一化为 `work/blocks.jsonl`，`scripts/main.py layout` → `full_text.md`、`document_model.json`、`figure_model.json`、`work/ordered_blocks.jsonl` |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 结构 + task.md | Agent 写 `work/fields.json`，`scripts/main.py finalize` → 逐字段填值、证据映射、`report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | `scripts/main.py verify --input /input --output /app/output --work /app/work`；退出码非 0 则修复重跑 |

- **阶段 0**：读 `case.json` 与 `task.md`，扫描 `/input` 识别材料；`bootstrap` 自动处理缺 `case.json`/坏 JSON/缺材料三种情况并写合法骨架。`plan.json` 把 `output_contract` 逐字段转成“来源 + 证据要求”的提取计划，是后续所有填充动作的核对基准。
- **阶段 1**：用 Harness 的 `pdf-text-tool` 逐页取文本与 bbox，转成 `work/blocks.jsonl`（每行 `page/x0/top/x1/bottom/text/source`；不同 Harness 输出形状可经 `scripts/main.py import-blocks --file <harness.json>` 归一化）。运行 `layout` 做**确定性版面分析**：`x0` 直方图谷底判双栏、跨栏元素按 top 插入、页眉页脚按“贴边 + 跨页重复 + 页码”分离、表格按坐标网格重建并标记 `needs_review`。无文字层扫描件用 `pdf-render-tool`+`ocr-tool`，块标 `source=ocr`；只有纯文本时 `import-text` 降级为线性行，标 `plain-text`。
- **阶段 2**：按 `output_contract` 逐字段推导答案。Agent 写 `work/fields.json`：

```json
{"fields": {"<字段名>": {
  "value": null,
  "status": "reported | not_reported | source_conflict | extraction_failed | low_confidence",
  "locator": "p3.c1.b5",
  "quote": "可选；脚本用 locator 从提取层取逐字原文",
  "confidence": "high | medium | low",
  "type": "text | table | figure | equation",
  "pending_human": "可选：需人工接管的说明"
}}}
```

未报告写 `not_reported`，冲突写 `source_conflict`，读不出写 `extraction_failed`，低置信写 `low_confidence`；**绝不编造数值或结论**。
- **阶段 3**：`verify` 校验 `result.json` 契约（字段齐全、状态合法、每条 evidence 有 locator+quote、`status=ok` 时全部字段 `reported`）；退出码非 0 时修复重跑。每次落盘前更新 `change_log`。重复运行得到一致的版面/结构/证据结果（确定性，无随机成分）。

## 5. 自检清单（对应评分维度，交付前逐条勾选）

- [ ] `result.json` 存在且为合法 JSON；含 `case_id`、`status`、全部 `output_contract` 字段、`field_status`、`sources`、`uncertainty`、`pending_human`、`change_log`（调用与易用/完整性）。
- [ ] 正文逐字提取：不漏行、不丢段；页眉页脚与脚注已从正文分离并单独保留（提得全）。
- [ ] 多栏按版面顺序输出：不串栏、不错行、相邻段落不拼成一句（排得对）。
- [ ] 章节层级、表格行列与合并单元格、公式上下标/希腊字母、图表题注可继续处理（拆得清）。
- [ ] 每段文字、每张表格可指回页码与区块；读不出的部分如实标 `extraction_failed`/`needs_review`（核得回）。
- [ ] 每个数值/结论都有 `locator + 逐字 quote`；冲突来源都记录为 `source_conflict`（可核验性）。
- [ ] 字段四态齐全：`reported / not_reported / source_conflict / extraction_failed`（完整性）。
- [ ] 未报告内容不编造；缺软件/缺数据写入 `limitations`，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各降级为合法结果，退出码 0（异常处理）。
- [ ] 交付前 `python3 -B scripts/main.py --help`、`scripts/selftest.py`、`scripts/main.py verify` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

- 缺 `case.json`/坏 JSON：`status=input_error`，`errors` 记录原因，契约缺省为 `answer`，仍写合法骨架。
- 缺 PDF 或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出全部缺口，不编造章节与数值。
- 单文件 >2MB：跳过并在 `errors` 记录 `oversize_skipped`，继续处理其余材料。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`、`scanned`、`image_table`、`garbled_font`）与人工接管位置（`pending_human`），不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 `partial`。
- 写盘失败/未捕获异常：由 `main.py` 最外层兜底写最小合法产物（至少 `case_id + status + errors + limitations`），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 最小调用示例（示意，非正式案例）

```bash
python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work
# …阶段1：Agent 用 pdf-text-tool 提取后归一化为 work/blocks.jsonl…
python3 -B scripts/main.py layout --input /input --output /app/output --work /app/work
# …阶段2：Agent 依据 task.md 与 document_model.json 写 work/fields.json…
python3 -B scripts/main.py finalize --input /input --output /app/output --work /app/work
python3 -B scripts/main.py verify --input /input --output /app/output --work /app/work
python3 -B scripts/selftest.py
```

示意输出（标为示例，不冒充正式案例结果）：

```json
{"case_id": "example-001", "status": "partial",
 "answer": null,
 "field_status": {"answer": "not_reported"},
 "sources": [], "uncertainty": {"not_reported": ["answer"], "conflicts": [], "low_confidence": []},
 "pending_human": [], "change_log": [{"step": "bootstrap", "event": "skeleton_written"}]}
```

本 Skill 的中间表示与脚本实现见 `references/`；scripts 只用标准库，无第三方依赖。
