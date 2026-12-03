---
name: relation-graph-arrow-layout
description: 面向科研关系图（通路图、机制图、网络图、流程关系图）的箭头校正与版面重排：从材料抽取实体/关系与文字证据，校正箭头方向与类型，消除节点重叠与边交叉，输出分层可编辑 SVG 与 PNG/PDF，并给出可复核的 arrow_audit / layout_audit / evidence_map。触发词：关系图、箭头校正、通路图重排、机制图、SVG 重绘、版面重排。
version: 1.0.0
---

# 科研关系图·箭头校正与版面重排（relation-graph-arrow-layout）

## 1. 角色与何时使用

负责「来源材料 → 关系图模型 → 箭头校正 → 版面重排 → 可编辑图稿 → 合规导出件」的完整链路。
适用：机制图、信号通路图、结构关系图、流程图、概念关系图的重绘与返工。

不适用：统计数值计算与统计方法选择、海报美化、论文正文写作、艺术插画。
判定成功不看美观，只看三点可检验标准：
① 每个实体、关系、箭头方向与类型都能追溯到材料逐字片段（locator + quote）；
② 图例、配色、箭头语义与数据逐项一致，改 spec 后能重绘；
③ 交付物同时含可编辑源文件与可打开的导出件。

本版侧重点：**评分维度对齐**——把五个评分维度逐条映射到流程步骤与自检项
（见 §6 与 `references/score-checklist.md`），并在保持完整性的前提下强化
「箭头校正」与「版面重排」这两个领域能力（见 §5 与 `references/arrow-semantics.md`）。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（SVG / DOT / GraphML / GML / 边表 CSV·TSV·JSON / 论文 PDF / 文字说明 / 位图草图）
由 case.json 指定路径，通常在 `/input/` 下。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补实体、基因名、浓度、时间点或单位。**
输入发现是「先发现、后假设」：不假设固定文件名/键名；文本按 `utf-8-sig` 读取并容错；
单文件超过 2MB 跳过并记录。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：包含 case.json 的 `output_contract` 全部字段（缺值给
`null`/`[]`，不改名不删键），并增补本包字段。最小结构如下：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "tool": "...", "status": "ok|failed", "font_check": "..."}],
  "graph": {"nodes": [{"id": "n1", "label": "...", "evidence_id": "ev_000"}],
            "edges": [{"id": "e1", "source": "n1", "target": "n2", "relation": "activation",
                       "evidence_id": "ev_001"}]},
  "arrow_audit": [{"edge_id": "e1", "drawn": "...", "corrected": "...", "action": "reversed|type_corrected|...",
                   "status": "corrected|confirmed|inferred|pending_human", "evidence_id": "ev_001"}],
  "layout_audit": {"method": "hierarchical|force", "before": {"overlaps": 0, "crossings": 0},
                   "after": {"overlaps": 0, "crossings": 0}},
  "provenance": [{"element": "n1", "kind": "entity", "evidence_id": "ev_000", "mapping": "node label=..."}],
  "evidence_map": [{"id": "ev_000", "claim_kind": "entity|relation", "claim": "...", "source_ref": "...",
                    "locator": {"source": "...", "anchor": "..."}, "quote": "逐字原文",
                    "status": "confirmed|inferred|pending_human|conflict|not_reported",
                    "basis": "text|ocr", "maps_to": ["n1"]}],
  "sources": [{"ref": "graph.dot", "path": "/input/graph.dot", "locator": "text", "used_for": "图结构"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。
字段语义与箭头规范见 `references/arrow-semantics.md` 与 `references/score-checklist.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → graph.json + evidence_map.json |
| 2 校正成图导出 | 7–12 min | ≤20 | graph → 校正/重排 → figure.svg → PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用，只用 Python 标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取**：`python scripts/main.py extract ...` 发现材料、解析图结构（SVG/DOT/GraphML/GML/边表）
   与文字证据，写 `/app/work/graph.json`、`/app/work/evidence_map.json`、`/app/work/extraction_report.json`。
3. **校正与重排**：`python scripts/main.py analyze ...` 做箭头审计（方向/类型交叉核对文字证据）
   与版面重排（DAG 分层 / 非 DAG 力导向 + 重叠消除），写 `figure_spec.json`、`arrow_audit.json`、`layout_audit.json`。
4. **成图**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
5. **导出**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`
   （外部渲染器优先，缺失时纯标准库光栅兜底）。
6. **校验与收尾**：`python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`；
   再 `python scripts/main.py merge --result ...`，逐条过 §6 清单，置 status。

也可用 `python scripts/main.py run --input /input --out /app/output --work /app/work` 一键跑完整管线。

## 5. 箭头校正与版面重排（本包领域核心）

- **箭头语义**：箭头形状 → 关系类型（实心三角=激活、T 横杠=抑制、空心三角=转化、小圆=催化、
  菱形=结合、P=磷酸化、双向=可逆结合）。箭头始终在目标端；`A 激活 B` 必须画成 `A -> B`。
- **文字交叉核对**：把材料文本中的动词短语（激活/促进/抑制/阻断/磷酸化/结合/转化/transport 等，
  见 `core.py` 的 `VERB_PATTERNS`）与每条边的端点标签匹配；反向命中则翻转，类型不符则修正，
  产出 before/after 的 `arrow_audit`。无文字证据时保留原始方向并标 `inferred`。
- **版面重排**：DAG 用分层（rank）布局，非 DAG 用确定性力导向；再做重叠消除与交叉计数，
  产出 `layout_audit` 的 before/after 指标。布局确定性：固定种子、稳定排序。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据机器可互指；`basis="ocr"` 时 sources 标「OCR 识别，需人工复核」。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→图结构→校正→重排→成图→导出」，不是套模板插画
- [ ] 每个实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、箭头标记与边关系类型逐项一致
- [ ] 覆盖实体、关系、方向、图例、标注等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 改 `figure_spec.json` 后重跑 render 能重绘（数据驱动，无硬编码坐标）
- [ ] 输出可编辑 SVG，改标签不整张重画（文本为 `<text>`，节点/边分组）
- [ ] change_log 如实记录动作与返工轮次

**创新增益（15）**
- [ ] 文字→实体/关系清单的抽取方法可说明（§5 + arrow-semantics.md）
- [ ] 图例与边关系同源（改关系即改图例，legend 由 edges 派生）
- [ ] 导出前合规检查（validate）真实运行，有 exit code 与 issues

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性布局），异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] 箭头语义规范 / 配色预设 / 导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案、不预写测试产物）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。
完整映射表见 `references/score-checklist.md`。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，并在 sources 标「OCR 识别，需人工复核」。
- 位图草图 → 结构无法自动解析，标 `needs_vision`，不做猜测。
- 缺外部渲染器（rsvg-convert/inkscape/chromium/resvg）→ 用纯标准库光栅兜底，
  `export_files` 标 `tool="stdlib-raster"`、`font_check="greeked-preview"`，权威文本在 SVG。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体/关系不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本与边界

从 Skill 根目录调用（全部只用 Python 标准库，外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold|extract|analyze|render|export|validate|merge|run ...`
- `python -B scripts/selftest.py`：自检（正常/空输入/坏 JSON 三场景，退出码 0 通过）

实现分层：`main.py`（薄调度）→ `core.py`（解析/审计/布局/渲染/导出/校验）。
边界：只解决关系图的箭头校正与版面重排；不做统计计算、不做位图美化；抽象过度会降低可复核性，
故不追求「通用大而全」。
