---
name: relation-arrow-fixer
description: 从科研关系图（SVG 源图、图数据表、文字关系描述）抽取节点与有向边，对照关系真值校正箭头方向与箭头类型（激活/抑制/无箭头），按层次布局重排版面，交付可编辑分层 SVG 与 PNG/PDF 导出件，并输出逐条可复核的证据映射与契约自检结果。适用于关系图、机制图、信号通路的箭头修正与版面重排；不用于统计数值计算、海报美化或论文正文写作。
version: 3.0.0
---

# 关系图箭头校正与版面重排（relation-arrow-fixer）

## 1. 角色与适用场景

负责「来源关系图 → 箭头/类型校正 → 版面重排 → 合规导出」的完整链路：解析图中节点与有向边，
对照材料给出的关系真值（relations/edges/ground_truth 或 CSV/JSON 数据表），修正三种错误——
**方向倒置、箭头类型错误（抑制画成激活、激活画成抑制、误加/漏加箭头）、版面混乱**——并把结果
落成可编辑 SVG 与 PNG/PDF。判定成功看三条可检验标准：

1. 每个节点、每条边（方向 + 箭头类型）都能指回材料的逐字片段（locator + quote）；
2. 校正后的方向/类型与真值逐项一致，重排后布局符合层次规则（上游在左、下游在右）；
3. 交付物同时含可编辑源文件与合规导出件，`result.json` 覆盖题目 output_contract 全部字段。

不适用：统计数值计算、海报封面版式、论文正文与文献综述。**判定成功不看美观，只看可复核性与一致性。**

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、**output_contract**（必须原样回填全部键）、
  以及可能直接内嵌的关系真值（`relations` / `edges` / `ground_truth` 等键）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（源 SVG、PNG 草图、CSV/TSV 关系表、JSON 图数据）由 `case.json` 指定路径，通常在 `/input/` 下。
**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补节点名、关系方向或箭头类型。** 无文本层 PDF 或
纯图片草图需 OCR/视觉识别时，如实标注识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：先回填题目 `output_contract` 的全部字段（缺值给 `null`/`[]`，不改名、不删未知键），
再增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized", "tool": "rsvg-convert",
     "status": "ok|failed", "reason": ""}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "edge",
     "claim": "A --activation--> B",
     "source_ref": "case.json#relations",
     "locator": "case.json#relations#edge[0]",
     "quote": "{\"source\": \"A\", \"target\": \"B\", \"type\": \"activation\"}",
     "status": "confirmed", "basis": "text", "maps_to": ["e1"]}
  ],
  "provenance": [{"element": "e1", "kind": "edge", "source_ref": "case.json#relations",
                  "mapping": "A --activation--> B", "version": "v1", "confirmed": true}],
  "sources": [{"ref": "figure.svg", "path": "/input/figure.svg", "locator": "whole", "used_for": "源图"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "stages": {}, "case_keys": []}
}
```

字段语义与箭头/版面规则见 `references/figure-grammar.md`；逐条校验见 `references/contract-checklist.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算（本包侧重点）

总预算 **900 秒、64 次模型请求**。**前 3 分钟内必须先落盘一版 `result.json`（status=partial），
之后只做增量改进；每一步都写 `/app/work/state.json` 阶段时间戳，进程中断后可续跑、可审计。**
脚本只做确定性工程（解析/校正/重排/导出/校验），语义判断（补全真值、OCR 识别）由 Agent 完成。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + state.json |
| 1 抽取 | 3–7 min | ≤20 | 材料 → graph.json + correction_plan.json + evidence_map 增量 |
| 2 成图导出 | 7–12 min | ≤20 | graph.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架；契约未知键以占位值回填。
2. **抽取与校正计划**：`python scripts/main.py extract ...` 发现材料、解析 SVG 图元、抽取关系真值，
   写 `/app/work/graph.json`（nodes/edges/corrections/truth）与 `/app/work/correction_plan.json`。
   随后 **Agent 必须读实际材料**，补全脚本无法自动判断的语义（图片 OCR、文本规则、缺省关系），
   逐条写 evidence_map（locator + 逐字 quote），并同步回 result.json 的 sources/uncertainty。
3. **成图**：`python scripts/main.py render --spec /app/work/graph.json --svg /app/output/figure.svg`。
   edit 模式原位改写源 SVG（反转方向、改箭头类型、重排坐标）；rebuild 模式由图模型重建 SVG。
4. **导出与自检**：`python scripts/main.py export --svg ...`；再
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result ... --graph ... --plan ...`，
   逐条过 §6 清单，修复方向/类型/图例不一致，补 limits，置 status。

## 5. 箭头语义与版面规则

- 箭头类型三类：`activation`（三角箭头 →）、`inhibition`（T 形杠 ⊣）、`plain`（无箭头/结合）。
  真值中的别名（促进/抑制/上调/下调/↑/↓/→/⊣）由脚本归一化；**抑制≠激活、上游≠下游、包含≠并列**。
- 方向判定：边的 source→target 必须与真值一致；倒置则反转路径（直线交换端点，贝塞尔反转控制点）。
- 版面重排：默认左→右层次布局（上游层在左），可用 `rules.direction` 改上下布局；层内节点等距对齐，
  同一输入重复运行结果一致（确定性）。
- 每条校正都带 evidence_id 与逐字 quote，写入 SVG 的可溯源属性 `data-evidence-id`/`data-source-ref`
  （脚本自动把 evidence_map 的 maps_to 落到图元，见 figure-grammar.md）。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→抽取→校正→重排→导出」，不是套模板插画
- [ ] 每条边的方向、箭头类型与真值一致（抑制≠激活、上下游不倒置、无箭头≠有箭头）
- [ ] 图中不出现材料中不存在的节点名/关系/箭头类型
- [ ] 图例/配色/标记与数据表分类逐项一致
- [ ] 覆盖节点、边、箭头、标注、图例、单位、子图编号等必要图面元素
- [ ] evidence_map 每条都有 locator + 逐字 quote，可独立复核

**使用增益（25）**
- [ ] 改真值/图数据后能重绘（改 graph.json 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 箭头方向反转/类型改写的方法可说明（§5 与 figure-grammar.md）
- [ ] 数据表驱动图例/箭头重绘（legend 与 edges 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 层次布局/箭头标记/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 SVG 文本层或纯图片草图 → Agent 用 OCR/视觉重建图模型，`sources` 标注「OCR 识别，需人工复核」。
- 缺字体 → 用通用字体并记录替换；无法嵌入则 `font_check="none"` 并写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，`export_files` 记 `failed+reason`，status=partial，**不伪造 PNG/PDF**。
- 材料缺失或矛盾 → 写 uncertainty；不确定的箭头不画或标「推测」，绝不编造节点名/方向/箭头类型。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本与依赖

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <graph.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --graph <graph.json> --plan <plan.json>`
- `python scripts/main.py state --work <dir>`（打印阶段时间戳）
- `python -B scripts/selftest.py`（自检）

外部渲染器优先级：rsvg-convert → inkscape → cairosvg → magick；全部缺失时 export 诚实记 failed。
依赖清单、边界与维护信息见 `references/contract-checklist.md` 末尾。
