---
name: sci-figure-export-check
description: 科研绘图「规范导出与文件检查」Skill：从 /input 的 case.json、task.md 与材料（文字、数据表、草图、PDF）生成可编辑分层 SVG 与合规 PNG/PDF 导出件，并做投稿参数自检与证据溯源。核心强化点是「中间表示与可复核」：先落 plan.json（导出计划，由 output_contract 派生）与 figure_model.json（结构化图模型，图元绑定 evidence_id），渲染、导出、校验三者只消费该模型，保证模型、图稿、导出件全程可对账。适用于机制图、流程图、结构关系图、概念示意图与图表导出检查；不用于统计建模、海报美化或论文正文写作。
version: 3.0.0
---

# 科研绘图·规范导出与文件检查（sci-figure-export-check）

## 1. 角色与适用场景

负责「来源材料 → 结构化图模型 → 可编辑图稿 → 合规导出件 → 文件自检」的完整链路。
判定成功不看美观，只看五个可检验标准：① 图中每个实体、关系、数值、单位都能指回材料
逐字片段（locator + quote）；② 图例、配色、坐标与所依据数据逐项一致，改模型即可重绘；
③ 交付物同时含可编辑 SVG 源文件与真实可打开的 PNG/PDF；④ result.json 回填 case.json
的 output_contract 全部字段，不改名不删除；⑤ 导出参数（尺寸/dpi/色空间/字体）与
检查结论如实记录，缺项写 uncertainty，不编造。

适用：机制图、流程图、结构关系图、概念示意图、图表编辑与导出检查。
不适用：统计数值计算与统计方法选择、海报封面版式、论文正文与文献综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（输出契约）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（论文 PDF、数据表、草图、文本）由 case.json 或 `/input/` 目录给出。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补实体、基因名、浓度、时间点或单位。**
PDF 用 `scripts/main.py extract` 调 pdftotext 抽取；无文本层时用 OCR 并标注「OCR，需人工复核」。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，含 `case_id` 与 case.json `output_contract` 的**全部字段
（原样回填）**，并增补标准字段：`status`、`primary_outputs`、`editable_source_files`、
`export_files`、`provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、
`errors`、`degradations`、`change_log`、`runtime`。骨架示例：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true,
                             "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600,
                    "height_px": 1000, "dpi": 300, "color_space": "RGB",
                    "font_check": "rasterized", "tool": "rsvg-convert", "note": ""}],
  "provenance": [{"element": "n1", "kind": "entity", "evidence_id": "ev_001",
                  "source_ref": "paper.pdf", "mapping": "label=...", "version": "v1",
                  "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "entity", "claim": "...",
                    "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"},
                    "quote": "逐字原文", "status": "confirmed", "basis": "text",
                    "maps_to": ["n1"], "notes": ""}],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "used_for": "机制关系"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图模型 schema 见 `references/figure-model.md`；核对项见
`references/contract-checklist.md`。各数组为空时必须在对应字段或 `uncertainty` 说明原因，
不得静默省略。

## 4. 中间表示（本版侧重点）

两级结构化中间产物，渲染/导出/校验只消费它们，保证可复核与可重绘：

- `plan.json`（导出计划）：由 case.json + task.md + output_contract 派生，声明
  `case_id`、`figure_kind`、`required_files`、`export_spec`（formats/dpi/尺寸）、
  `materials`、`decisions`、`unknowns`。改导出要求只需改这里，重跑 export 即可。
- `figure_model.json`（图模型）：画布 canvas、图层 layers、图元 elements（node/edge/
  text/rect/line/table）、图例 legend、evidence_map、revision。每个图元带
  `evidence_id`/`source_ref`，渲染器写成 SVG 的 `data-evidence-id`/`data-source-ref`。

可复核链路：`materials_text.json → figure_model.json → figure.svg → figure.png/pdf →
export_records.json → result.json`。validate 会对账「模型图元 id ↔ provenance ↔ SVG」。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 result.json（status=partial）**，之后只做增量改进。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → plan.json + figure_model.json + result.json(partial) |
| 1 抽取建模 | 3–7 min | ≤20 | 实际材料 → materials_text.json + 回填 figure_model.json/evidence_map |
| 2 成图导出 | 7–12 min | ≤20 | figure_model.json → SVG → PNG/PDF → export_records.json |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 status=partial 骨架；随后读 plan.json 确认 `figure_kind` 与 `export_spec`。
2. **抽取材料**：`python scripts/main.py extract ...` 写 `/app/work/materials_text.json`；
   逐字读文本，抽取实体、关系（激活/抑制/包含/并列/上下游/因果/时序/映射）、数值与单位、
   图例项；每条证据写 locator + 逐字 quote 到 `figure_model.json` 的 evidence_map。
3. **回填模型**：编辑 `figure_model.json`，把图元坐标/标签/样式/evidence_id 填实；
   关系方向必须与原文一致（抑制≠激活、上下游不倒置、包含≠并列）。
4. **生成源文件**：`python scripts/main.py render --model /app/work/figure_model.json --svg /app/output/figure.svg`。
5. **导出与自检**：`python scripts/main.py export --svg ... --model ... --plan ...`，
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output --work /app/work`。
6. **合并收尾**：`python scripts/main.py merge --result ... --plan ... --model ... --work ...`，
   逐条过 §6 清单，修复实体/方向/图例不一致，补 limitations，置 status，最后跑 validate 至退出码 0。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→图模型→图稿→导出件」，不是套模板插画
- [ ] 每个实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖实体、关系、图例、标注、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源（locator + 逐字 quote），可独立复核

**使用增益（25）**
- [ ] 改 `export_spec` 或改模型后能重跑 render/export 重绘
- [ ] 输出可编辑 SVG（分层 `<g>`、可改标签），不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 两级中间表示（plan.json / figure_model.json）可说明、可被 validate 对账
- [ ] 导出参数与图例同源于模型（legend 与 elements 同一来源）
- [ ] 导出前合规检查（validate）真实运行，退出码可接入 CI

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图与导出
- [ ] 重复运行稳定产出（模型无随机、布局确定性）
- [ ] 缺数据/缺字体/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] 图模型 schema、配色/图例规范、导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，sources 标「OCR 识别，需人工复核」。
- 缺 rsvg-convert/inkscape → 用标准库兜底渲染 PNG（5x7 位图字体）与 PDF（Type1 Helvetica），
  `export_files.font_check` 标 `rasterized_stdlib`/`partial`，CJK 占位如实写入 note。
- 缺字体 → font-discovery 找替代并记录替换；无法嵌入则 font_check="none" 写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 status=failed+reason，result 置 partial。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不冒充 complete；不伪造评测分数与运行结果。

## 8. 脚本与边界

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold|extract|render|export|validate|merge ...`
- `python -B scripts/selftest.py`

边界：一个 Skill 只解决「科研图生成 + 规范导出 + 文件检查」一类任务；没有真实材料时输出
`insufficient_evidence` 并列出缺口，不用示例填充；不在 SKILL.md 预写任何正式案例答案。
