---
name: sci-figure-lean
description: 从科研材料（文字、数据表、草图）抽取事实，生成可编辑分层 SVG 示意图，完成 PNG/PDF 规范导出与文件自检。精简版取舍：单一 spec 驱动、确定性布局、图例与图元同源、逐字证据溯源、诚实降级。适用于机制图、流程图、结构关系图与图表编辑；不做统计推断、海报美化或论文正文。
version: 3.0.0
---

# 科研绘图与规范导出（sci-figure-lean）

## 1. 角色与何时使用

负责「来源材料 → 可编辑图稿 → 规范导出件」的完整链路：读取材料中的实体、关系、数值、单位与图例项，按确定性布局生成分层 SVG，导出 PNG/PDF 并逐项自检。判定成功只认三点：① 图中每个实体/关系/数值/单位都能指回材料逐字片段；② 图例、配色、标记与图元共用同一套样式映射，改 spec 可重绘；③ 交付物同时含可编辑源文件、真实导出件与满足契约的 result.json。

不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画美化、论文正文与文献综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、输出约束（含 `output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（论文 PDF、数据表、草图）由 case.json 指定，通常在 `/input/` 下。**必须先读实际文件内容**，禁止仅凭文件名或领域标签脑补实体、基因名、浓度、时间点或单位。PDF 无文本层时用 OCR，并如实标注识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：包含题目 `output_contract` 的全部字段（缺值给 `null`/`[]`，未知键原样保留）、`case_id`、`status`、主产物、`sources`、`uncertainty`、`change_log`，以及本包强化的 `evidence_map`（逐字溯源）与 `provenance`。核心骨架：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "partial|complete|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000, "dpi": 300, "color_space": "RGB", "font_check": "editable|rasterized|none", "tool": "", "status": "ok|failed|skipped", "note": ""}],
  "provenance": [{"element": "n1", "kind": "entity", "evidence_id": "ev_001", "source_ref": "", "mapping": "", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "entity|relation|value|legend", "claim": "", "source_ref": "", "locator": {"page": 3, "anchor": ""}, "quote": "逐字原文", "status": "confirmed|inferred|pending_human|conflict|not_reported", "basis": "text|ocr", "maps_to": ["n1"], "notes": ""}],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "used_for": ""}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与导出预设见 `references/contract-presets.md`。各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与预算

总预算 **900 秒、64 次模型请求**，分四阶段；**前 3 分钟内必须落盘一版 `result.json`（status=partial）**，之后只做增量改进。

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json + sources/uncertainty 增量 |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python3 scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也要先写 `partial` 骨架。
2. **抽取事实**：`python3 scripts/main.py extract ...` 发现材料并抽取 PDF 文本，写 `/app/work/extraction_report.json`。随后读实际文本，形成实体/关系（激活/抑制/结合/顺序/包含/并列/转化）、数值与单位、图例项，逐条写 `/app/work/evidence_map.json`（locator + 逐字 quote）与 `/app/work/figure_spec.json`。
3. **生成源文件**：`python3 scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python3 scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；再 `python3 scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python3 scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json`，逐条过 §6 清单，置 status。

## 5. 证据溯源与确定性

- `evidence_map` 每条必须含 `locator` 与逐字 `quote`；缺任一者 validate 报错。
- 五态：`confirmed` / `inferred`（notes 写推理）/ `pending_human` / `conflict`（两来源都记录）/ `not_reported`（显式负向核验）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，图元与证据可机器复核。
- 图例与图元共用同一 `STYLE_MAP`（见 core.py），改色改标记自动同步；同一 spec 两次渲染字节一致。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→图稿→导出」，不是套模板插画
- [ ] 实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据逐项一致
- [ ] 覆盖实体、关系、图例、标注、单位、子图编号等必要元素
- [ ] 每条 provenance/evidence_map 可定位到来源，独立复核

**使用增益（25）**
- [ ] 改 spec 重跑 render 可重绘
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字→实体关系清单的抽取方法可说明（§5）
- [ ] 图例与图元同源（同 STYLE_MAP）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] STYLE_MAP/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python3 -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 标 `basis:"ocr"` 需人工复核；无 pdftotext → 写 uncertainty。
- 缺字体/渲染器 → 导出记 `failed/skipped` + reason，保留 SVG 源文件，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log；不伪造评测分数与运行结果。

## 8. 脚本与文件

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python3 scripts/main.py {scaffold|extract|render|export|validate|merge} ...`
- `python3 -B scripts/selftest.py`
- 实现与样式映射：`scripts/core.py`；契约与导出预设：`references/contract-presets.md`。
