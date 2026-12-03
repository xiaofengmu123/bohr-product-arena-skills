---
name: sci-text-proofreader
description: 从科研图稿（SVG/PDF/图片）抽取全部文字，按案例给定的勘误与中英双语排版规则修正文字、补齐双语标注，导出可编辑 SVG 与 PNG/PDF，并为每处改动保留 locator 与逐字 quote 的证据链。适用于文字勘误、术语/单位统一、中英双语排版；不用于重绘机制图、统计数值计算或海报美化。
version: 2.0.0
---

# 科研图稿文字修正与中英双语排版（sci-text-proofreader）

## 1. 角色与适用场景

负责「源图稿 → 文字清点 → 勘误与双语排版 → 可复核导出件」全链路。判定成功看三点可检验标准：
① 每处改动都能指回案例规则或图中既有事实，并带 locator + 逐字 quote；② 只改文字，不改几何路径与科学内容，改数据后重跑可复现；③ 交付物同时含可编辑 SVG 与合规导出件。
不适用：重绘机制图、统计数值计算、海报美化、论文正文写作。

## 2. 输入契约

运行时固定输入：
- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（含必产字段）。
- `/input/task.md`：题目总体要求与评分维度。

材料由 case.json 指定路径或直接放在 `/input/` 下。**先扫描实际文件再假设，禁止仅凭文件名脑补术语、单位或双语词表。** PDF 无文本层时用 pdftotext/OCR，并如实标注识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：先**原样回填** case.json 中 `output_contract` 的全部键（缺值填 null，不改名、不删未知键），再增补：

- `case_id`、`status`（`complete|partial|failed|insufficient_evidence`）
- `primary_outputs` / `editable_source_files` / `export_files`（主产物、可编辑源文件、导出件）
- `provenance`、`evidence_map`（图元级溯源，每条带 locator 与逐字 quote）
- `sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`

各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。字段语义与排版规则见 `references/bilingual-rules.md`，中间产物 schema 见 `references/work-plan-schema.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分五阶段，任何阶段都不等收尾才写文件。**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–8 min | ≤22 | 实际材料 → extraction_report.json + work_plan.json + sources/uncertainty 增量 |
| 2 修正排版 | 8–12 min | ≤20 | work_plan.json → figure.svg（勘误 + 双语标注） |
| 3 导出自检 | 12–14 min | ≤10 | SVG → PNG/PDF → validate |
| 4 收尾 | 14–15 min | ≤4 | merge → 终版 result.json(status) |

步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取清点**：`python scripts/main.py extract ...` 写 `extraction_report.json` 与 `work_plan.json` 草稿；随后读实际文本，把每处勘误/双语改动填入 work_plan.json（含 `element`、`original`=逐字 quote、`replacement`、`kind`、`reason`、`basis`）。
3. **应用排版**：`python scripts/main.py render --plan /app/work/work_plan.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg ...`；再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **收尾**：`python scripts/main.py merge --result ... --plan /app/work/work_plan.json`，逐条过 §7 清单，修复方向/术语/编号不一致，补 limits，置 status。

## 5. 文字修正与双语排版规范

- 只做 case.json/task.md 明确要求、或图中已有事实支撑的改动；**不得编造术语、单位或双语词表**。
- 勘误类型：错别字、术语统一、单位规范、编号一致、字体字号、中西文间距；双语：中文标签补英文、英文补中文，中英之间留一个半角空格（如「温度 Temperature」）。
- 中文用 Noto Sans CJK SC / Source Han Sans CN，英文用 Arial / Noto Sans；SVG `font-family` 写全回退链；改文字不动 `x/y/text-anchor` 与几何路径。
- `original` 必须是改动前逐字原文；OCR/pdftotext 来源在 sources 标「需人工复核」。

## 6. 证据溯源规范

- `evidence_map` 每条必含 `locator`（element/页面/section）与 `quote`（改动前逐字原文），缺任一者 validate 直接报错。
- `status` 五态：`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`；冲突不隐藏，缺失写 pending_human 或 not_reported。
- 渲染器把 `evidence_id`/`source_ref` 写入 SVG 的 `data-evidence-id`/`data-source-ref`，图元与证据可机器复核。

## 7. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「图稿→抽取→修正排版→导出」，不是套模板插画
- [ ] 每处改动与原图/案例一致，勘误方向正确、编号与术语不颠倒
- [ ] 图中不出现材料中不存在的术语/单位/双语词
- [ ] 双语标签、字号、间距、单位逐项一致
- [ ] provenance/evidence_map 每条可定位、可独立复核

**使用增益（25）**
- [ ] 改 work_plan 重跑 render 可重绘；SVG 可编辑且不改几何
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字抽取→勘误清单的方法可说明（§5/§6）
- [ ] 双语词表与文本同源（glossary 与 entities 一处维护）
- [ ] 导出前 validate 真实运行

**可靠体验（10）**
- [ ] 按本文件可独立完成一次出图；重复运行稳定
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/词表/导出预设可复用；沉淀可分享案例与经验

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 8. 降级策略

- 缺文本层/图片 → 用 OCR/pdftoppm，sources 标「OCR 识别，需人工复核」；无法识别写 pending_human，不编造。
- 缺字体 → font-discovery 找替代并记录；无法嵌入则 `font_check=none` 并写 uncertainty。
- 缺 rsvg-convert/inkscape → 保留 SVG 源文件，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的改动不落盘或标「推测」，绝不编造术语/单位/双语词。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 9. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用并捕获失败）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --plan <plan.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --plan <plan.json> --work <dir>`
- `python scripts/selftest.py`（交付前自检）
