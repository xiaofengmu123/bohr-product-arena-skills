---
name: sci-bio-count-errorbar
description: 从生物实验材料（论文 PDF、数据表、文字描述）抽取样本计数、误差值与样本量，生成并编辑可溯源的确定性 SVG 柱状/散点图（含误差线、n 标注、个体数据点），并完成 PNG/PDF 导出与契约自检。核心强化点是「自检与确定性」：scripts/selftest.py 全链路自检，同输入两次运行得到字节一致的 figure.svg。适用于样本计数、菌落计数、细胞计数等需要误差线（SD/SEM/95%CI）的科研统计图；不用于机制图、显微组图、海报美化或统计假设检验本身。
version: 2.0.0
---

# 科研绘图·生物实验样本计数与误差线（sci-bio-count-errorbar）

## 1. 角色与何时使用

本 Skill 负责「来源材料 → 可编辑图稿 → 合规导出件」的完整链路：从材料中抽取
分组、样本计数、误差值、误差线类型与样本量 n，按图形语法绘制柱状图或散点图，
再导出 PNG/PDF，并产出满足题目 output_contract 的 result.json。

适用：样本计数 / 菌落计数 / 细胞计数等「计数 + 误差线」的科研统计图。
不适用：机制通路图、荧光显微组图、统计假设检验与效应量计算、海报排版。
判定成功只看可检验标准，不看美观：
① 每个数值、误差、n 与单位都能追溯到材料的逐字片段（locator + quote）；
② 误差线类型（SD/SEM/95%CI）与 n 在图面明确标注，且与来源一致；
③ 柱状图基线从零开始，个体数据点在 n 较小时可见；
④ 同输入两次运行 figure.svg 字节一致；交付物同时含可编辑 SVG 与真实导出件。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（论文 PDF、CSV/TSV/JSON 数据表、文字稿）由 case.json 指定或直接放在
`/input/` 下。**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补组名、计数、
误差、n 或单位。** PDF 解析用 `pdftotext -layout`；无文本层时标 `ocr_needed` 并
如实注明识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，其内容为：**case.json 的 `output_contract`
全部字段（缺失时回填 null/[]，不改名、不删除）**，再增补以下标准字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "figure_files": ["figure.svg"],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true,
     "editable_text": true, "deterministic": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 171, "color_space": "RGB", "font_check": "rasterized",
     "tool": "rsvg-convert", "note": ""}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "series", "claim": "Control count=12 SD=1.5 n=3",
     "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"},
     "quote": "逐字原文", "status": "confirmed", "basis": "text",
     "maps_to": ["s1"], "notes": ""}
  ],
  "provenance": [{"element": "s1", "kind": "series", "evidence_id": "ev_001",
                  "source_ref": "paper.pdf", "mapping": "label=... value=... error=... n=...",
                  "version": "v1", "confirmed": true}],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "used_for": "计数与误差"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "contract_fields": []}
}
```

字段语义与图面语法见 `references/figure-grammar.md`，逐条检查清单见
`references/contract-checklist.md`。各数组为空时必须在对应字段或 `uncertainty`
中说明原因，不得静默省略。**export_files 中 dpi 为按实际光栅化尺寸计算的
`width_px / (svg_width_inch)`，不是印刷 DPI 承诺。**

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段不等收尾才写文件；
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json |

具体步骤（脚本均从 Skill 根目录用相对路径调用，`python -B scripts/...`）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 status=partial/failed 骨架。
2. **抽取**：`python -B scripts/main.py extract ...` 发现材料、抽取 PDF 文本、
   保守生成 `figure_spec_auto.json`（仅数据表列名有把握时的提示，不覆盖 agent 的
   `figure_spec.json`），写 `/app/work/extraction_report.json`。随后读实际文本，形成
   可核对清单：分组、计数、误差值、误差线类型（SD/SEM/95%CI）、样本量 n、单位、
   图注项；每条写 `/app/work/evidence_map.json`（locator + 逐字 quote）与
   `/app/work/figure_spec.json`。
3. **生成源文件**：`python -B scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python -B scripts/main.py export --svg /app/output/figure.svg ...`；
   再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python -B scripts/main.py merge --result ... --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --work /app/work`，
   逐条过清单，修复数值/误差/n/图例不一致，补 limitations，置 status。

## 5. 证据溯源规范

每个关键结论 / 数值 / 图元都必须能指回材料逐字片段：

- `evidence_map` 每条必须含 `locator`（结构化定位：page/section/anchor）与
  `quote`（逐字原文）；缺任一者 validate 报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、
  `not_reported`（材料未记载，用于显式负向核验「无 n / 无误差类型」）。
- 渲染器把 `evidence_id` 写成 SVG 的 `data-evidence-id`，图元与证据可机器复核；
  `basis="ocr"` 时 sources 标「OCR 识别，需人工复核」。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→图稿→导出」，不是套模板插画
- [ ] 每个分组、计数、误差、n、单位与来源一致（SD≠SEM、误差不放大/缩小）
- [ ] 图中不出现材料中不存在的组名/计数/误差/n/单位
- [ ] 误差线类型与 n 在图面明确标注，图例与数据逐项一致
- [ ] 柱状图基线从零开始；小 n 时个体数据点可见
- [ ] evidence_map/provenance 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 figure_spec.json 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字描述→实体/数值/误差清单的抽取方法可说明（§5）
- [ ] 数据表驱动成图与图例（CSV/TSV/JSON 保守自动成谱，图例与 series 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 配色/误差线规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 pdftoppm/OCR 补图，并在 sources 标「OCR 识别，需人工复核」。
- 缺字体 → 用 font-discovery 找替代并记录替换；无法嵌入则 font_check="none" 写 uncertainty。
- 缺渲染器 → 保留 SVG 源文件，export_files 记 failed+reason，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的数值不画或标「推测」，绝不编造组名/计数/误差/n/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充 complete；
  不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python -B scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python -B scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python -B scripts/main.py merge --result <result.json> --evidence <evidence_map.json> --spec <spec.json> --work <dir>`
- `python -B scripts/selftest.py`（交付前自检）

实现层见 `scripts/core_impl.py`。figure_spec.json 的字段语义见
`references/figure-grammar.md`。
