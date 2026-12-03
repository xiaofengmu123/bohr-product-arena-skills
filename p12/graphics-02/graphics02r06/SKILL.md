---
name: sci-graph-arrow-layout
description: 从科研关系图（SVG / 位图 / PDF / 数据表）抽取图模型，校正箭头方向与语义箭头类型、重排版面，产出分层可编辑 SVG 与 PNG/PDF 导出件；以 figure_model.json、plan.json、evidence_map.json 三层中间产物保证每个修改可溯源、可复核、可重绘。适用于机制图、通路图、流程图、结构关系图的箭头校正与版面重排；不用于统计数值计算、海报美化或论文正文写作。
version: 2.0.0
---

# 科研关系图：箭头校正与版面重排（sci-graph-arrow-layout）

## 1. 角色与适用场景

负责「来源图 → 图模型 → 校正计划 → 可编辑图稿 → 导出件」的完整链路。核心任务只有两类操作：
**箭头校正**（方向对错、箭头类型是否与语义一致）与**版面重排**（降交叉、消重叠、分层对齐）。
判定成功不看美观，只看四点可检验标准：① 每条边的方向与箭头类型都能追溯到材料语义；
② 版面重排后实体关系层级不倒置、交叉与重叠减少且布局可解释；③ 交付物同时含可编辑 SVG
源文件与可打开导出件；④ 每个改动都在 plan.json 中留 before/after + 理由 + 证据。

不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画美化、论文正文与文献综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（若有，必须原样回填全部键）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（SVG、PNG/JPG 位图、PDF、JSON/CSV 数据表、草图）由 case.json 指定路径，通常在 `/input/` 下。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补实体名、基因名、浓度、时间点或单位。**
SVG 用脚本解析；无文本层的位图/PDF 用 pdftoppm/OCR 或模型视觉读取，并在 sources 标注
「OCR/视觉识别，需人工复核」。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：原样回填 case.json `output_contract` 全部字段（如
`editable_source_files`、`export_files`、`provenance`），并至少补足下列字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized|none|embedded",
     "tool": "rasterize|rsvg-convert|inkscape|...", "note": ""}
  ],
  "figure_model": "figure_model.json",
  "plan": "plan.json",
  "evidence_map": "evidence_map.json",
  "provenance": [
    {"element": "e1", "kind": "edge", "evidence_id": "ev_001",
     "source_ref": "input.svg", "mapping": "edge from=n1 to=n2 arrowhead=triangle",
     "version": "v1", "confirmed": true}
  ],
  "sources": [{"ref": "input.svg", "path": "/input/input.svg", "locator": "node#n2",
               "used_for": "箭头方向语义"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面/箭头语法见 `references/figure-grammar.md` 与 `references/contract-checklist.md`。
各数组为空时必须说明原因，不得静默省略。

## 4. 中间表示与可复核（本版侧重点）

本包与「直接改 SVG」的差异在于引入三层结构化中间产物，使每次修改都**可复核、可重放**：

- `figure_model.json` —— 图的唯一事实源：nodes（id/label/kind/shape/坐标）、edges
  （from/to/kind/arrowhead/dashed/label）、orientation、legend、annotations。渲染器是它的
  纯函数，**改模型重跑 render 即可重绘**，不整张重画。
- `plan.json` —— 校正计划：每条 `decisions` 记录 `target`、`action`（flip_direction /
  change_arrowhead / reroute / move_node / relabel）、`before`、`after`、`reason`、`evidence_id`；
  `layout` 记录算法、方向、重排前后交叉/重叠计数。
- `evidence_map.json` —— 每个关键结论/改动含 `locator`（page/section/anchor 或
  `node#id`/`edge#id`）与 `quote`（逐字原文）；状态五态：confirmed / inferred /
  pending_human / conflict / not_reported。

三者由 `merge` 汇入 result.json 的 provenance / evidence_map；渲染器把
`data-model-node` / `data-model-edge` / `data-evidence-id` 写入 SVG 图元，实现模型↔图元↔证据互指。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 建模 | 3–7 min | ≤20 | 实际材料 → figure_model.json + plan.json + evidence_map.json 增量 |
| 2 成图导出 | 7–12 min | ≤20 | figure_model.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **发现与抽取**：`python scripts/main.py extract ...` 发现材料、解析 SVG 元素、抽取 PDF 文本，
   写 `/app/work/extraction_report.json`。位图/无文本层时用模型视觉或 OCR 读标签与箭头，
   如实标注识别来源。
3. **建图模型**：读实际内容，形成可核对清单（实体、关系与方向、箭头类型、图例、数值单位），
   写 `/app/work/figure_model.json`；对每处箭头方向/类型做出校正判断，写 `/app/work/plan.json`
   与 `/app/work/evidence_map.json`（locator + 逐字 quote）。
4. **渲染源文件**：`python scripts/main.py render --spec /app/work/figure_model.json --svg /app/output/figure.svg`。
   版面用确定性分层算法（简化 Sugiyama），同一模型重复渲染结果一致。
5. **导出与自检**：`python scripts/main.py export --spec ... --svg ... --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py merge ...`，逐条过 §7 清单，修复方向/类型/图例/层级
   不一致，补 uncertainty/limits，置 status。

## 6. 箭头语义与版面规则

箭头类型（triangle=激活/促进/流、bar=抑制、hollow=继承/归属、diamond=组成、circle=聚合/起点、
double=双向、none=无向/关联）与方向判定、版面分层/对齐/避让规则见 `references/figure-grammar.md`。
方向取反与类型改错都要在 plan.json 留下理由与证据。

## 7. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→图模型→校正→图稿→导出」，不是套模板插画
- [ ] 每条边的方向、箭头类型与来源语义一致（激活≠抑制、上下游不倒置、因果不倒置）
- [ ] 版面重排后层级不颠倒、交叉与重叠减少，布局方向统一
- [ ] 图中不出现材料中不存在的实体名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖节点、边、箭头、图例、标注、单位、标题等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 figure_model.json 重跑 render，SVG/PNG 同步更新）
- [ ] 输出可编辑 SVG，改标签/箭头不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字/图形→图模型→校正计划的抽取方法可说明（§4、§6）
- [ ] 图例与 edges 同源于 figure_model，改一处全局一致
- [ ] plan.json 记录每个 before/after，validate 校验模型↔图元↔证据一致性且真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性布局、固定随机种子），异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全（references/ 两个文件）
- [ ] 图语法/配色/布局预设/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 8. 降级与诚实标注

- 缺文本层 → OCR/视觉识别，sources 标「OCR/视觉识别，需人工复核」。
- 缺字体 → 找替代并记录；PNG 文本栅格化时 `font_check="rasterized"`，非 ASCII 近似渲染写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty/pending_human；不确定的箭头/实体不画或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 9. 脚本（从 Skill 根目录调用，仅 Python 标准库）

- `python scripts/main.py scaffold|extract|render|export|validate|merge ...`
- `python scripts/main.py pipeline --input /input --out /app/output --work /app/work`（骨架→建模占位→渲染→导出→校验的一条龙，供 Agent 分阶段增量替代）
- `python -B scripts/selftest.py`（合成夹具全链路自检，退出码 0）
- 参数缺省：`--input /input`、`--out /app/output`、`--work /app/work`；实现见 `scripts/core_impl.py`。
