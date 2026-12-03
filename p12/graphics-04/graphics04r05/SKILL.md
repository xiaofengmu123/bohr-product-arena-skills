---
name: figure-bilingual-typesetter
description: 从科研图材料抽取文字元素，修正文字错误并做中英双语排版，产出可溯源、可编辑的分层 SVG 与真实 PNG/PDF，并按 case.json 的 output_contract 完整回填 result.json（含 change_log）。适用于文字修正、双语标签重排、图表文字编辑；不用于统计计算、海报美化或论文正文。
version: 3.0.0
---

# 科研绘图·文字修正与中英双语排版（figure-bilingual-typesetter）

## 1. 角色与何时使用

负责「科研图材料 → 文字清单 → 修正/双语方案 → 可编辑图稿 → 合规导出」全链路。判定成功
看三点可检验标准：① 每条文字修正与翻译都能指回来源元素 id 与逐字原文；② 图例、配色、
坐标、几何布局与来源逐项一致，只改文字不动图形；③ result.json 逐字段对齐 case.json 的
output_contract，且 change_log 如实记录每一步。

适用：科研示意图文字纠错、中英双语标签重排、图例/轴标签/单位符号修正、上下标与基因斜体
修正。不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画美化、论文正文写作。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：案例标识、任务说明、材料路径、**output_contract**（字段来源）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件由 case.json 指定，通常在 `/input/` 下（SVG/PNG/JPG/PDF/文本）。**必须先读实际
文件内容，禁止仅凭文件名或领域标签脑补基因名、浓度、时间点或单位。** 工作目录
`/app/work/`，最终产物写 `/app/output/`（含 result.json）。输入读取用 utf-8-sig 容错，
单文件超 2MB 跳过并记录。

## 3. 输出契约

必须产出 `/app/output/result.json`。内容由两部分组成：

1. **契约键原样回填**：读取 case.json 的 `output_contract`（兼容 `outputContract`/
   `contract`/`result_schema` 等键），全部字段缺值给 `null`/`[]`/`{}`，不改名、不删键。
2. **标准键增补**：`case_id`、`status`、`primary_outputs`、`editable_source_files`、
   `export_files`、`content_map`、`evidence_map`、`sources`、`uncertainty`、
   `pending_human`、`errors`、`degradations`、`change_log`、`runtime`。

`status` 用 `complete|partial|failed`；`change_log` 每步追加 `time`+`action`+`detail`；
`evidence_map` 每条必含 `locator` + `quote`（逐字）。字段语义与自检见
`references/contract-checklist.md`，文字修正与双语排版规范见
`references/bilingual-layout.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。四阶段，任何阶段都先落盘再增量改进。**前 3 分钟内
必须先写一版 result.json（status=partial），之后只做增量改进，不整段重写。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 材料 → text_inventory.json + plan.json + 证据增量 |
| 2 排版导出 | 7–12 min | ≤20 | plan.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（均在 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读不到 case.json 也要先写 status=partial/failed 骨架，缺契约用默认字段并写 uncertainty。
2. **抽取文字**：`python scripts/main.py extract --input /input --work /app/work`，写
   `/app/work/text_inventory.json` 与 `plan_template.json`。随后逐条读实际文字，形成修正/
   双语方案：`corrected_text`、`correction.kind`、`translation`、`bilingual_mode`、
   `segments`（上下标）、`evidence_id`。每条写 `evidence_map`（locator=SVG 元素 id，
   quote=原文字逐字），存 `/app/work/plan.json` 与 `/app/work/evidence_map.json`。
   位图输入先用视觉识读/OCR 补文字坐标，来源标 `basis: "ocr"`。
3. **应用方案**：`python scripts/main.py apply --plan /app/work/plan.json --svg <源.svg> --out /app/output/figure.svg`。
   脚本只做 plan→SVG 的确定性映射，改文字不动几何。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --plan /app/work/plan.json --evidence /app/work/evidence_map.json`；
   再 `python scripts/main.py finalize --result /app/output/result.json --work /app/work --svg figure.svg`。
   回填 `primary_outputs`/`editable_source_files`/`export_files`/`sources`，按导出结果诚实置
   status（导出全部 ok 且无 pending 才 complete），逐条过 §5 清单后终验 validate。

## 5. 自检清单（提交前逐条勾选）

- [ ] 走通「材料→文字清单→修正/双语→SVG→导出」，不是套模板插画
- [ ] 每个修正/翻译都带 locator + 逐字 quote，可独立复核
- [ ] 图中不出现材料不存在的基因名/浓度/时间点/单位；上下标、单位、斜体逐项正确
- [ ] 双语主行清晰、副行字号 0.75–0.8 倍、基线对齐、不遮挡数据
- [ ] result.json 契约键不缺漏，status/sources/uncertainty/change_log 齐备
- [ ] 可编辑 SVG 文字是真实 `<text>`；PNG 有 IHDR、PDF 有 `%PDF-`（无渲染器则记 failed）
- [ ] 改 plan.json 重跑 apply 能重绘；change_log 如实记录返工轮次
- [ ] 交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）

## 6. 降级与诚实标注

- 缺 PDF/位图文本层 → OCR/视觉识读，sources 标「OCR 识别，需人工复核」。
- 缺字体 → 用 font-family 回退链并记录替换；无法嵌入则 `font_check="none"` 写 uncertainty。
- 缺渲染器 → 保留可编辑 SVG，export_files 记 `status:"failed"` + `reason`，不伪造 PNG/PDF。
- 材料缺失/矛盾 → 写 uncertainty；不确定的改动不画或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测
  分数与运行结果。

## 7. 脚本

从 Skill 根目录用相对路径调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --work /app/work`
- `python scripts/main.py apply --plan <plan.json> --svg <in.svg> --out <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --plan <plan.json> --evidence <evidence.json>`
- `python scripts/main.py finalize --result <result.json> --work <dir> --svg figure.svg`
- `python -B scripts/selftest.py`

实现见 `scripts/main.py`（调度）与 `scripts/core_impl.py`（契约归一化、SVG 抽取/排版、
导出、校验、合并）。
