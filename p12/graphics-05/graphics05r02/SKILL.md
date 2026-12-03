---
name: xrd-figure-audit-repair
description: 对科研 XRD 图稿执行自查与修复：抽取图中的坐标轴/峰位/物相/图例信息，按粉末衍射规范逐项核对，修复或重绘为分层可编辑 SVG，并导出 PNG/PDF、生成带证据溯源的 result.json。适用于 XRD 谱图纠错、脚本重绘与图稿合规检查；不用于统计计算、海报美化或论文正文写作。
version: 2.0.0
---

# XRD 图稿自查与修复（xrd-figure-audit-repair）

## 1. 角色与何时使用

负责「材料（图稿/数据/脚本）→ 自查 → 修复 → 可编辑图稿 + 导出件 + result.json」的完整链路。
核心不是画漂亮图，而是三个可检验标准：① 每个实体、关系、数值、单位都能追溯到材料；
② 图例、配色、坐标、峰位与数据逐项一致，改 spec 后能重绘；③ 交付物同时含可编辑 SVG 与真实导出件。

适用：XRD 谱图纠错、物相峰位/指标化核对、数据驱动重绘、期刊图稿合规检查。
不适用：统计数值计算与统计方法选择、海报美化、论文正文与文献综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（图稿 PNG/PDF/SVG、数据 CSV/TSV/DAT、绘图脚本、说明文档）由 `case.json`
指定或直接放在 `/input/` 下。**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补
物相、峰位、波长、hkl 或单位。** PDF 无文本层时用 `pdftotext`/`pdftoppm`/OCR，并如实
标注识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，回填题目 `output_contract` 全部字段，并增补：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "ok": true, "width_px": 1600,
     "height_px": 1000, "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
     "tool": "rsvg-convert", "note": ""}
  ],
  "check_report": {"findings": [], "count": 0, "summary": {}},
  "provenance": [
    {"element": "curve_0", "kind": "entity", "evidence_id": "ev_ds_01",
     "source_ref": "data.csv", "mapping": "label=... color=#...", "version": "v1", "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "check", "claim": "...", "source_ref": "data.csv",
     "locator": {"page": 1, "anchor": "x∈[20,110]"}, "quote": "逐字原文",
     "status": "confirmed", "basis": "text", "maps_to": ["chk_x_unit"], "notes": ""}
  ],
  "sources": [{"ref": "data.csv", "path": "/input/data.csv", "locator": "auto",
               "used_for": "xrd_pattern", "sha256_short": "..."}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与证据五态见 `references/contract-checklist.md`；XRD 逐项检查点见
`references/xrd-checklist.md`。数组为空必须在 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 自查抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map + check_report + figure_spec |
| 2 修复成图 | 7–12 min | ≤20 | figure_spec/SVG → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `partial/failed/insufficient_evidence` 骨架。
2. **自查抽取**：`python scripts/main.py inspect ...` 发现材料、抽取 SVG/PDF/脚本/数据文本，
   写 `/app/work/extraction_report.json`；随后**由 Agent 读实际文本与图（必要时视觉读图）**，
   逐项过 `references/xrd-checklist.md`，把实体/关系/峰位/图例项写入
   `/app/work/evidence_map.json`、`/app/work/check_report.json` 与
   `/app/work/figure_spec.json`（每条带 locator + 逐字 quote）。
3. **修复成图**：`python scripts/main.py repair ...`。有数据→重绘 SVG；有 SVG→原位编辑；
   仅栅格→复制栅格并叠加修正标签层（诚实标注，不伪装矢量）。
4. **导出**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`。
5. **合并校验**：`python scripts/main.py merge --result /app/output/result.json --input /input --work /app/work`，
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`，
   逐条过 §5 清单，修复实体/方向/图例不一致，补 limits，置 status。
   一键顺序执行可用 `python scripts/main.py run ...`。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→自查→修复→导出」，不是套模板插画
- [ ] 每个实体、峰位、hkl、单位、图例与来源一致（抑制≠激活不适用；2θ≠θ、a.u.≠counts）
- [ ] 图中不出现材料中不存在的物相/峰位/波长/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖坐标轴、峰标注、图例、单位、辐射源、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 `/app/work/figure_spec.json` 重跑 repair）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 自查方法可说明（§4 + references/xrd-checklist.md）
- [ ] 数据表驱动图例与曲线重绘（legend/peaks 与 datasets 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，并在 `sources` 标「OCR 识别，需人工复核」。
- 缺渲染器 → PNG 用纯标准库光栅化降级并标 `font_check=bitmap-minimal`；PDF 标
  `ok=false` + reason，不伪造 PDF。
- 渲染/导出失败 → 保留 SVG 源文件，`export_files` 记 failed+reason，status=partial。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定的峰位/物相不画或标「推测」，绝不编造。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 7. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py inspect --input /input --out /app/output --work /app/work`
- `python scripts/main.py repair --input /input --out /app/output --work /app/work`
- `python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`
- `python scripts/main.py merge --result /app/output/result.json --input /input --work /app/work`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python scripts/main.py run --input /input --out /app/output --work /app/work`
- `python -B scripts/selftest.py`

实现分层：`main.py`（调度层）→ `core_impl.py`（确定性实现）。目录结构
`SKILL.md + scripts/{main,core_impl,selftest}.py + references/{xrd-checklist,contract-checklist}.md`，
共 6 个文件，路径全部相对。
