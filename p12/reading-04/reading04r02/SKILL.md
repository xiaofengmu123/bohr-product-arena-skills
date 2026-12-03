---
name: sci-multidoc-compare
description: 多文档比较与整合 Skill：读取 /input/comparison-workorder.json 与全部语料论文，产出统一字段的比较矩阵（source_document_id + paragraph_id + 逐字证据）、可比性判定、结论一致性/冲突归因与可复核 result.json。适用于科研阅读中多篇论文的共同字段抽取、方法与条件对齐、结论一致性判断和跨文档证据整合。
version: 1.0.0
---

# sci-multidoc-compare：多文档比较与整合

## 1. 角色与何时使用
本 Skill 把「同一研究问题下的多篇真实论文」整合为**可逐格对照、可逐格回溯**的比较结果：统一字段抽取、方法与条件对齐、结论一致性与冲突归因、跨文档证据卡片。交付物为比较矩阵（comparison_matrix）、可比性判定（comparability）、一致性分析（consistency）与逐字证据（sources）。

适用：需要比较 2 篇及以上论文的字段、方法、条件、指标、结论或局限，并回答「对得齐、填得准、说得清、查得回」的科研阅读任务。
不适用：单篇论文摘要（不能满足多文档比较）；没有原文定位要求的泛化问答。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`、`/input/task.md`、`/input/comparison-workorder.json` 与全部语料文档（PDF/图片/文本，可能在子目录）。
- **先扫描 `/input` 发现文件**，不假设固定文件名/键名：PDF 按魔数 `%PDF-` 识别，图片按 PNG/JPEG 魔数识别；`comparison-workorder.json` 按文件名或含 `source_document_id`/`papers`/`documents` 字段识别。
- 工作目录 `/app/work`（临时），最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；`output_contract` 的全部键必须原样回填，缺值给 `null`/`[]`，未知键不删除、不改名。
- `comparison-workorder.json` 给出比较任务、论文清单与字段范围；缺失时从 case.json/task.md 推断，但论文清单缺失属于材料不足。
- 脚本一律用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约
- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`：字符串；
  - `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
  - `comparison_matrix`：每行一篇论文，每格含 `value / unit / metric_def / source_document_id / paragraph_id / page / locator / quote / extraction_status`；
  - `comparability`：对 `task / metric / units / material / pollutant / budget` 六项给出 `comparable | conditionally_comparable | noncomparable | unreported` 及原因；
  - `consistency`：结论一致/部分一致/冲突判定，冲突归因到 `sample | method | condition | metric | unreported`；
  - `sources`：数组，每项含 `locator` 与逐字 `quote`，可加 `page`/`type`/`source_document_id`/`paragraph_id`；
  - `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
  - `pending_human`、`errors`、`degradations`、`limitations`、`runtime`、`change_log`。
- 除 result.json 外可产出 `report.md`（人类可读整合报告）、`comparison_matrix.csv`、`evidence_map.json`、`full_text.md` 等可编辑产物；`result.json` 为硬性必需。
- 关键结论、数值、单位、指标口径必须能回到材料逐字片段；同一指标多来源冲突时**两项都记录并标 `source_conflict`**，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 partial 结果骨架，之后只做增量改进，任何异常都不许留空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 早落盘 | 0–3 min | ≤6 | /input 全部文件 | 运行 `scripts/bootstrap.py` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 逐篇提取与段落索引 | 3–9 min | ≤22 | PDF + 骨架 | 逐页文本、paragraph_id/locator 索引、`full_text.md`、`evidence_map.json` 初稿 |
| 2 两级对齐与逐格填值 | 9–12.5 min | ≤26 | 初稿 + workorder | 字段字典对齐、条件归一、comparison_matrix 逐格填值 |
| 3 一致性与冲突归因 | 12.5–14 min | ≤10 | 矩阵 | comparability、consistency、`report.md` |
| 4 自检定稿 | 14–15 min | — | result.json | `verify.py` + `selftest.py` 自检并修正，最后落盘 |

- 阶段 0：读 case.json、task.md、comparison-workorder.json，识别论文清单，运行 `python3 -B scripts/bootstrap.py`；缺文件/坏 JSON 时脚本自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页提取文本与坐标块（bbox），为每段分配稳定 `paragraph_id`（`doc索引:p页码:段序`），扫描件或无文字层用 pdf-render-tool + ocr-tool，结果标 `source=ocr`。
- 阶段 2：按 `references/field-dictionary.md` 的字段字典做**两级对齐**（先统一字段定义，再归一数据集版本/样本量/划分/基线/指标口径），逐格填值；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`；**不混池不同数据集或不同染料**。
- 阶段 3：对可比单元格做结论一致性判定，冲突必须归因到样本/方法/条件/指标并给依据；不可比或未报告项原样保留。
- 阶段 4：`python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json`；退出码非 0 时修复后重跑；`selftest.py` 验证降级路径。
- 每次落盘前更新 `change_log`（时间戳 + 动作 + 阶段）；重复运行结果一致（确定性，无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、comparison_matrix、comparability、consistency、sources、uncertainty、change_log（调用与易用）。
- [ ] 每篇论文成行、字段成列，落到同一套字段定义，不各写各的（对得齐）。
- [ ] 每格取值来自它标注的那篇论文，单位、数据集、指标口径随值记录（填得准）。
- [ ] 结论一致/冲突有判定，且指出差异来自样本/方法/条件/指标（说得清）。
- [ ] 每格可回溯到 source_document_id + paragraph_id + 页码 + 逐字 quote（查得回）。
- [ ] 六项可比性（task/metric/units/material/pollutant/budget）逐项判定，不可比/未报告原样保留，不混池（可比性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺 workorder、缺 PDF 四种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`verify.py --help`、`selftest.py --help` 与 selftest 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略
- 缺论文清单或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造章节与数值。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用 pdf-text-tool 可用部分，诚实降级为 partial。
- 同一论文多版本：以 workorder 指定的 source_document_id 为准，版本冲突记 `source_conflict`。
- 结论互相矛盾且无法归因：记入 `uncertainty.conflicts`，不强行择一。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 最小调用示例（示意，非正式案例结果）
```bash
# 阶段 0：早落盘 partial 骨架
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
# 阶段 1：用 Harness pdf-text-tool 逐页提取 -> /app/work/full_text.md + evidence_map.json
# 阶段 2-3：按 references/field-dictionary.md 逐格填值、可比性判定、冲突归因
# 阶段 4：自检
python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
python3 -B scripts/selftest.py
```
示意 result.json 节选（值均为合成示例，不代表任何真实案例）：
```json
{
  "case_id": "EXAMPLE-not-a-real-case",
  "status": "ok",
  "answer": null,
  "comparison_matrix": [{
    "source_document_id": "paper-a",
    "cells": [{
      "field": "metric", "value": "98", "unit": "%",
      "metric_def": "removal efficiency",
      "source_document_id": "paper-a", "paragraph_id": "doc0:p3:2",
      "page": 3, "locator": "doc0:p3.col2.b2",
      "quote": "removal efficiency reached 98%",
      "extraction_status": "reported"
    }]
  }]
}
```
