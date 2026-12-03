---
name: xrd-figure-auditor
description: 对 XRD 衍射图稿执行可溯源的「自查—修复—导出」闭环：抽取材料中的 2θ/强度/hkl/物相等事实，按 XRD 领域清单定位缺陷并修复，生成分层可编辑 SVG 与 PDF/PNG 导出件，产出满足 output_contract 的 result.json。核心强化点是自检与确定性：内置 scripts/selftest.py 与逐条可勾选清单，保证同一输入快照两次运行产出一致。用于 XRD 图稿核查与修复；不用于非衍射谱图、统计建模或论文正文写作。
version: 2.0.0
---

# XRD 图稿自查与修复（xrd-figure-auditor）

## 1. 角色与适用场景

负责「来源材料 → 缺陷清单 → 修复图稿 → 合规导出」的完整链路：抽取 XRD 事实
（衍射角 2θ、强度、峰位、hkl 指数、物相与参比卡片），按领域规则逐项自查，
修复坐标轴/单位/峰标注/图例等问题，交付可编辑源文件与可打开导出件。

判定成功不看美观，只看三点可检验标准：① 每个图元与数值能追溯到材料或金标准
（locator + 逐字 quote）；② 图例、峰位、单位与所依据数据逐项一致，改数据后
可重绘；③ 同输入两次运行产出一致，且产物含可编辑源文件与合规导出件。

不适用：非 XRD 谱图（质谱/红外/核磁）、统计建模、海报美化、论文正文与综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（论文 PDF、图像、CSV/XY 数据表、已有 SVG）由 case.json 指定路径，
通常在 `/input/` 下。**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补
峰位、hkl、浓度、波长或单位。** PDF 可能无文本层；无文本层时用 pdftoppm/OCR，
并在 sources 标注「OCR 识别，需人工复核」。工作目录 `/app/work/`，最终产物写
`/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，包含 `case_id` 与题目 `output_contract`
的全部字段（`editable_source_files`、`export_files`、`provenance`、`status`、
`sources`、`uncertainty`、`change_log` 等，**原样回填**），并增补本包强化字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
     "tool": "rsvg-convert", "status": "ok"}
  ],
  "provenance": [
    {"element": "peak-31.7", "kind": "peak", "evidence_id": "ev_001",
     "source_ref": "paper.pdf", "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "peak", "claim": "2θ=31.7° 为 (111)",
     "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"},
     "quote": "逐字原文", "status": "confirmed", "basis": "text",
     "maps_to": ["peak-31.7"]}
  ],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "used_for": "峰位与 hkl"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"seq": 1, "action": "scaffold", "detail": ""}],
  "runtime": {
    "started_at": "ISO8601",
    "determinism": {"guarantee": "content-stable",
                    "verified_by": "scripts/selftest.py",
                    "content_digest": "", "excluded_fields": ["runtime.started_at"]}
  }
}
```

字段语义与确定性规范见 `references/contract-checklist.md`；XRD 领域规则见
`references/xrd-checklist.md`。各数组为空时必须在对应字段或 `uncertainty`
中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) |
| 1 抽取自查 | 3–7 min | ≤20 | 实际材料 → extraction_report + figure_spec + checks + evidence_map |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial` 骨架。
2. **抽取**：`python scripts/main.py extract ...` 发现材料并抽取 PDF 文本与
   CSV/XY 数据，写 `/app/work/extraction_report.json` 与（若可）
   `/app/work/figure_spec.json`；再 `python scripts/main.py analyze ...`
   运行 XRD 自查规则，写 `/app/work/checks.json`。
3. **补证据**：读实际文本/数据，形成可核对清单（峰位、hkl、物相、单位、图例），
   每条写 `/app/work/evidence_map.json`（locator + 逐字 quote），并把来源写回
   result.json 的 provenance/sources。
4. **成图**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
5. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg ...`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py merge ...`，逐条过 §5 清单，修复
   峰位/方向/图例不一致，补 limits，置 status；交付前跑
   `python -B scripts/selftest.py`（退出码 0 为通过）。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→缺陷清单→修复→导出」，不是套模板插画
- [ ] 2θ 横轴与 Intensity 纵轴单位正确，峰位/hkl/物相与来源一致
- [ ] 图中不出现材料中不存在的峰位/浓度/波长/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖坐标轴、峰标注、图例、单位、辐射源、图题等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录修复动作与返工轮次

**创新增益（15）**
- [ ] 「图稿→缺陷清单」的核查方法可说明（references/xrd-checklist.md）
- [ ] 数据表驱动图例与峰位重绘（legend/peaks 与 series 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（selftest.py 验证同输入一致）
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

## 6. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，并在 sources 标注「OCR 识别，需人工复核」。
- 缺字体 → 用 font-discovery 找替代并记录替换；无法嵌入则 `font_check="none"`。
- 缺 SVG 渲染器 → 保留 SVG 源文件，export_files 记 `failed`+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的峰位/hkl 不画或标「推测」，
  绝不编造峰位、浓度、波长或单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成。

## 7. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py analyze --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --evidence <ev.json> --spec <spec.json>`
- `python -B scripts/selftest.py`（交付前自检，退出码 0 为通过）

## 8. 边界与维护

- 一个 Skill 只解决 XRD 图稿核查与修复一类任务，不追求通用大而全。
- 没有真实材料时输出「材料不足」而不是示例填充；不预写正式测试产物。
- 确定性只保证同输入同版本一致；升级 SKILL 版本后需重跑 selftest 确认。
