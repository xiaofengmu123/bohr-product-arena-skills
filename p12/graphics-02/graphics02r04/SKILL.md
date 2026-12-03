---
name: relgraph-arrow-fixer
description: 解析已有科研关系图（SVG/PNG/PDF），对照 case.json 的权威关系说明逐边校正箭头（方向倒置、激活/抑制等类型错误），确定性重排版面（分层+重心排序，降低节点重叠与边交叉），保留节点、标签、关系方向等科学内容，输出分层可编辑 SVG 与满足 output_contract 的 result.json。适用于机制图、通路图、流程图的关系箭头校正与版面重排；不用于统计绘图、生图美化或论文正文写作。核心原则：缺数据不编造，每个校正与不确定项都带 locator 与逐字 quote。
version: 2.0.0
---

# 关系图箭头校正与版面重排（relgraph-arrow-fixer）

## 1. 角色与适用场景

把「已有关系图 + 权威关系说明」变成「箭头正确、版面清晰、可编辑、可复核」的修正图。
适用：机制图、信号通路图、流程图、结构关系图的**箭头校正**（方向、激活/抑制/结合/包含
等端点语义）与**版面重排**（重叠、交叉、对齐、留白）。

判定成功不看美观，只看五点可检验标准：① 校正后的每条边方向与类型都能指回
ground truth 或材料原文（locator + 逐字 quote）；② 节点数、标签、关系内容不被篡改；
③ 版面重叠与边交叉减少且可量化（layout_report 前后对比）；④ 交付可编辑 SVG + 真实
导出件 + 满足 output_contract 的 result.json；⑤ 缺数据/无法判定时如实写
uncertainty/pending_human，绝不编造方向、类型、标签或数值。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`、可能的权威关系
  说明（`ground_truth` / `relationships` / `edges` / `graph` 等键）。
- `/input/task.md`：题目总体要求与评分维度。

原图（SVG/PNG/PDF）由 case.json 指定路径，通常在 `/input/` 下。**必须先读实际文件再
校正**，禁止凭文件名或领域标签脑补节点、关系、箭头方向。工作目录 `/app/work/`，产物
写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：包含 `case_id`，**原样回填** case.json
`output_contract` 的全部字段（缺值给 `null`/`[]`，不改名、不删未知键），并增补统一字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|ok",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"},
                      {"path": "figure.png", "format": "png"}],
  "figure_files": [{"path": "figure.svg", "kind": "svg"}],
  "corrections": [{"id": "cor_001", "action": "flip_direction+change_kind",
                   "from": "n1", "to": "n2", "kind": "activation",
                   "before": {"from": "n2", "to": "n1", "kind": "inhibition"},
                   "after": {"from": "n1", "to": "n2", "kind": "activation"},
                   "evidence_id": "ev_cor_001", "status": "confirmed"}],
  "layout_report": {"node_overlaps": 0, "edge_crossings": 0,
                    "nodes": 3, "edges": 2},
  "evidence_map": [{"id": "ev_1", "claim_kind": "edge", "claim": "...",
                    "source_ref": "case.json",
                    "locator": {"file": "case.json", "element": "edge e1"},
                    "quote": "逐字原文", "status": "confirmed", "basis": "text",
                    "maps_to": ["e1"]}],
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义见 `references/figure-grammar.md`，交付清单见 `references/contract-checklist.md`。
各数组为空必须在对应字段或 `uncertainty` 说明原因，不得静默省略。`status` 诚实：产物
齐全且 validate 通过、无 pending_human 才可 `complete`。

## 4. 核心方法：先解析，再 diff，后重排

1. **解析原图**：`extract` 解析 SVG 的 `data-object-id`/`data-from`/`data-to`/
   `data-kind` 得到 nodes/edges；无这些属性时回退到 `<text>`/`<line>`，端点未知则标记
   `unknown` 并写 uncertainty，不脑补。
2. **权威对照**：从 case.json 抽取 ground truth（nodes/edges，键名容错）。
3. **逐边 diff**：按 id 优先、其次 (from,to) 或倒置匹配，检出
   `flip_direction` / `change_kind` / `set_kind` / `rewire` / `add_edge` /
   `remove_edge`，每条校正记录 before/after/evidence_id/status。
4. **确定性重排**：分层（最长路径）+ 重心排序（downward/upward 交替 4 轮）降低交叉；
   反馈边单列，无层结构时网格回退；输出 `layout_report`（重叠数、交叉数、节点数、边数）。
5. **渲染与导出**：`render` 输出自包含箭头（激活→实心、抑制⊣横杠、双向↔、包含虚线空心、
   unknown 灰虚线无箭头）的可编辑 SVG，每条边带 `data-from/to/kind/corrected`；
   `export` 按渲染器链（rsvg-convert → inkscape → cairosvg → magick/convert）导出 PNG/PDF。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**；分四阶段，任何阶段不等收尾才写文件。
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + 目录 |
| 1 解析校正 | 3–7 min | ≤20 | 原图 + ground truth → graph_before/corrections/evidence/spec |
| 2 重排导出 | 7–12 min | ≤20 | spec → figure.svg → PNG/PDF → 自检 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用，仅标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 partial/insufficient_evidence 骨架。
2. **发现材料**：`python scripts/main.py inspect ...` 写 `/app/work/inventory.json`。
3. **解析校正**：`python scripts/main.py extract ...` 解析 SVG、抽取 ground truth、逐边
   diff、重排，写 `/app/work/{graph_before,ground_truth,corrections,evidence_map,figure_spec}.json`，
   并把 corrections/uncertainty/pending_human 增量写回 result.json。
4. **渲染**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
5. **导出**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`。
6. **校验**：`python scripts/main.py validate --input /input --result /app/output/result.json --output-dir /app/output`。
7. **合并收尾**：`python scripts/main.py finalize --input /input --result ... --evidence ... --spec ... --corrections ... --out /app/output`，
   逐条过 §6 清单，修复方向/类型/图例不一致，补 limits，置 status。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 已读实际材料与 ground truth，未脑补节点/关系/方向
- [ ] 每条校正有 before/after/evidence_id，可独立复核
- [ ] 校正后边方向与类型逐条等于 ground truth（抑制≠激活、方向不倒置、包含≠并列）
- [ ] 节点数、标签、关系内容未增删改，材料不存在的对象/浓度/时间点不出现
- [ ] 图例、箭头端点语义、子图编号等必要图面元素齐全
- [ ] provenance/evidence_map 每条都有 locator + 逐字 quote

**使用增益（25）**
- [ ] 改 ground truth 或 spec 重跑 extract/render 可重绘
- [ ] 输出可编辑 SVG，改标签/箭头不整张重画
- [ ] change_log 如实记录校正数、返工轮次与人工修改量

**创新增益（15）**
- [ ] 「解析→diff→重排」方法可说明（§4）；diff 记录 before/after
- [ ] layout_report 量化重叠/交叉，前后可对比
- [ ] validate 真实运行并捕获缺 locator/quote、缺产物、契约缺字段

**可靠体验（10）**
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON/缺 ground_truth 均退出码 0 且诚实记录，重复运行稳定
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 箭头语义表、分层布局、导出链可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 7. 降级与不确定性（本版侧重点）

缺数据、无法判定、工具缺失时**必须显式降级，禁止编造**：

- **校正置信阶梯**：`confirmed`（ground truth 明确）才自动应用；`inferred`（如原图边类型
  缺失，据 ground truth 补类型）应用但标注并写 uncertainty；`pending_human`（如多余边、
  端点未知、两来源冲突）**不自动应用**，原样保留并交人工。
- **来源不可读**：PNG/PDF 无文本层或 SVG 解析失败 → 用视觉/OCR 识读，sources 标
  `basis=ocr/vision` +「需人工复核」，写入 degradations。
- **导出失败**：无 rsvg-convert/inkscape/cairosvg 时，保留 SVG 源文件，export_files 记
  `failed+reason`，status=partial，不伪造 PNG/PDF。
- **材料缺失/矛盾**：写 uncertainty；不确定的箭头不画箭头（灰虚线）并标「待人工」，
  绝不编造方向、类型、标签、浓度、时间点或单位。
- **状态诚实**：所有 limitations 写入 uncertainty 与 change_log；不伪造评测分数与运行结果；
  缺 case_id 时 status=insufficient_evidence。

## 8. 脚本与目录

- `scripts/main.py`：scaffold / inspect / extract / render / export / validate / finalize。
- `scripts/core.py`：确定性实现（SVG 解析、diff、布局、渲染、导出、校验、合并）。
- `scripts/selftest.py`：交付前自检（空输入/坏 JSON/全链路/缺 ground_truth/导出降级）。
- `references/figure-grammar.md`、`references/contract-checklist.md`：规则与清单。

边界：一个 Skill 只解决「关系图箭头校正与版面重排」一类任务；没有真实材料时输出
`insufficient_evidence` 与缺口清单，不填示例内容。
