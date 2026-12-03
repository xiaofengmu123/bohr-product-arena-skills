---
name: xrd-figure-audit-repair
description: 面向 XRD 图稿的「契约优先、审计优先」自查与修复 Skill：先忠实回显 case.json 的 output_contract，再对 XRD 衍射谱运行声明式检查清单（横轴 2θ、强度单位、峰位/hkl、物相匹配、图例与叠图顺序、字体与可读性、证据溯源），把修复决策沉淀进单一 workbook.json，据此重绘可溯源分层 SVG 并导出/自检。适用于 XRD 衍射谱图稿的核对与修复；不用于 Rietveld 精修、晶体学定量计算、物相自动检索或论文正文写作。
version: 3.0.0
---

# XRD 图稿自查与修复（xrd-figure-audit-repair）

## 1. 角色与何时使用

本 Skill 负责「XRD 图稿 → 审计 → 修复图稿 → 合规导出」的完整闭环。它不是一个
通用画图模板，而是一个**先审计、后重绘**的可复核流程：先对给定图稿/数据逐条核对
XRD 学科规则，把每项结论写成带证据的审计条目，再依据审计结果生成修复后的图稿。

适用：XRD 衍射谱（单谱或叠图）、峰位与 (hkl) 标注核对、坐标轴与单位规范、
图例与序列对应、PDF 卡线对齐、以及图稿导出前的期刊参数自检。

不适用：Rietveld 精修与结构解析、Scherrer 粒径定量计算、物相自动检索、海报版式、
论文正文。判定成功不看美观，只看三件可检验的事：① 每个实体、峰位、单位、关系都能
溯源到材料片段（locator + 逐字 quote）；② 图例、坐标轴、峰标注与所依据数据逐项一致，
改数据后可重绘；③ 交付物同时含可编辑源文件与真实导出件，失败时如实标注。

## 2. 输入契约（先发现，再假设）

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、输出约束（`output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（PDF 论文、CSV/XY 数据、PNG/JPEG 图稿、SVG 草稿）由 `case.json` 指定路径，
通常在 `/input/` 下，也可能内嵌为 `materials/` 子目录。**必须先读实际文件内容，禁止
仅凭文件名或领域标签脑补峰位、物相、浓度、时间点或单位。** PDF 无文本层时用
`pdftoppm`/OCR 并如实标注「OCR 识别，需人工复核」。工作目录 `/app/work/`，最终产物
写 `/app/output/`（含 `result.json`）。

脚本只依赖 Python 标准库，外部转换器（rsvg-convert / inkscape / cairosvg / ImageMagick /
Chromium）经 `subprocess` 探测调用；`pdftotext`/`pdftoppm` 经 `subprocess` 调用。

## 3. 输出契约（contract-first）

第一步就把 `case.json` 的 `output_contract` **原样回显**进 `/app/output/result.json`：
缺值给 `null`/`[]`，不改名、不删未知键，并把发现到的键名记入 `runtime.case_keys`。
随后叠加本包的溯源与可靠性字段。目标结构如下（键名以 `case.json` 为准，此处为默认）：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000, "dpi": 300, "color_space": "RGB", "font_check": "rasterized", "tool": "rsvg-convert", "note": ""}],
  "provenance": [{"element": "peak(111)", "kind": "annotation", "evidence_id": "ev_001", "source_ref": "paper.pdf", "mapping": "annotation text=(111)", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "peak", "claim": "...", "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"}, "quote": "逐字原文", "status": "confirmed", "basis": "text", "maps_to": ["peak(111)"], "notes": ""}],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "locator": "p3", "used_for": "峰位与物相"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与审计规则见 `references/contract-guide.md` 与 `references/xrd-checklist.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 架构与中间表示（差异化设计）

与「按子命令线性跑批 + figure_spec.json 侧文件」的常见写法不同，本包采用三个取舍：

1. **契约优先**：`init` 先解析并回显 `output_contract`，再进入任何分析；未知键不改名、
   不删除，校验器按 `runtime.case_keys` 逐键核对，缺键即报错。
2. **审计优先**：核心不是画图，而是 `references/xrd-checklist.md` 的声明式规则表；
   `audit` 对每条规则产出 `pass/fail/na/pending` + `severity` + 证据；图面修复动作
   由审计结论**派生**，而非套模板。
3. **单一工作簿**：只维护一个中间表示 `/app/work/workbook.json`（含 `contract`、
   `audit`、`data_summary`、`plan` 四个视图），`render` 与 `validate` 都读它，
   避免多份侧文件漂移。校验顺序改为「契约校验(init) → 审计完备性(render 前) →
   产物可打开性(export 后)」三道闸门。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。**前 3 分钟内必须先落盘一版 `result.json`
（`status=partial`），此后只做增量改进**；任何中途异常都不留下空产物。

| 阶段 | 时间 | 请求 | 输入 → 输出 | 命令（相对 Skill 根目录） |
|-|-|-|-|-|
| 0 契约骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial) + workbook.json | `python scripts/main.py init --input /input --out /app/output --work /app/work` |
| 1 审计抽取 | 3–7 min | ≤20 | 实际材料 → workbook.json 的 audit/data_summary + evidence | `python scripts/main.py audit ...` |
| 2 重绘成图 | 7–12 min | ≤20 | workbook.json → figure.svg → PNG/PDF → validate | `python scripts/main.py render ...`、`export ...`、`validate ...` |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json | `python scripts/main.py finalize ...` |

步骤要点：① `init` 只回显契约并写骨架，读失败也写 `status=partial/failed`；② `audit`
读材料（PDF 文本、CSV 数据、图稿图像），逐条填 `xrd-checklist.md` 的规则，每条证据
带 locator + quote，写入 workbook；③ `render` 依据 plan 重绘 SVG（峰标注、图例、坐标轴
同源），图元带 `data-evidence-id`；④ `export` 尝试外部转换器，缺工具时保留 SVG 并记
failed+reason；⑤ `finalize` 合并 workbook → result.json，逐条过 §7 清单，置 status。

## 6. 证据溯源规范

每个关键结论/数值/图元都要能指回材料逐字片段：

- `evidence_map` 每条必须含 `locator`（page/section/anchor）与 `quote`（逐字原文），
  缺任一者 `validate` 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、`not_reported`（材料
  未记载，用于显式负向核验「无浓度/无时间点」）。
- 渲染器把 `evidence_id`/`source_ref` 写入 SVG 的 `data-evidence-id`/`data-source-ref`；
  `basis="ocr"` 时 sources 标「OCR，需人工复核」。冲突不隐藏；不虚构引用、DOI、数值。

## 7. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→审计→重绘→导出」，不是套模板插画
- [ ] 每个峰位、(hkl)、方向、层级与来源一致（横轴 2θ≠θ、峰位不漂移、物相不张冠李戴）
- [ ] 图中不出现材料中不存在的峰/物相/浓度/时间点/单位
- [ ] 图例项、配色、坐标轴与数据表分类和数值逐项一致
- [ ] 覆盖横轴、纵轴、图例、峰标注、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 改数据后能重绘（改 workbook.plan 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 图稿→审计清单的抽取方法可说明（§4 审计优先）
- [ ] 审计驱动图例/峰标注重绘（legend 与 audit 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（固定布局、确定性坐标），异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 规则表/检查清单/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python scripts/main.py selftest`（退出码 0 为通过）。

## 8. 降级与诚实标注

- 缺 PDF 文本层 → `pdftoppm`/OCR，sources 标注「OCR 识别，需人工复核」。
- 缺字体 → 记录替换并写 uncertainty；无法嵌入则 `font_check="none"`。
- 导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，`status=partial`，
  不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty/pending_human；不确定的峰不画或标「推测」，
  绝不编造峰位/物相/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 9. 脚本（相对路径调用，全部仅标准库）

- `python scripts/main.py init --input /input --out /app/output --work /app/work`
- `python scripts/main.py audit --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --work /app/work --svg /app/output/figure.svg`
- `python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python scripts/main.py finalize --result /app/output/result.json --work /app/work`
- `python scripts/main.py selftest`（无副作用，退出码 0 为通过）

边界与维护信息：只解决 XRD 图稿自查与修复一类任务；无真实材料时输出 `partial` 并列出
缺口，而非示例填充；交付前在干净环境重跑一次 `selftest`。
