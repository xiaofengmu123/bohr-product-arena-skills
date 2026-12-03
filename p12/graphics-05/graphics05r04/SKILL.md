---
name: xrd-figure-checker
description: 科研绘图技能：对 XRD（X 射线衍射）图稿做可溯源的自查与修复，产出可编辑分层 SVG、导出件与诚实标注局限（limitations/uncertainty）的 result.json。适用于 XRD 衍射谱、多谱叠加图、PDF 卡线图、物相标注图的检查与修复；不用于结构精修、定量相分析或非 XRD 图稿美化。
version: 2.0.0
---

# XRD 图稿自查与修复（xrd-figure-checker）

## 1. 角色与适用场景

负责「输入图稿/数据 → 逐项合规自查 → 有据修复出图 → result.json」的完整链路。
判定成功不看美观，只看三点可检验标准：① 每个检查结论、修复动作、图元都能指回
材料的逐字片段或数据行；② 坐标轴、单位、峰位、物相标注、PDF 卡号、图例与数据/
原文逐项一致；③ 缺数据、缺软件、无法核验时显式写 `limitations`/`uncertainty`，
绝不编造峰位、物相、卡号、hkl、单位。

不适用：结构精修与 Rietveld 定量、PDF 卡数据库检索替代、非 XRD 图稿美化、海报版式。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（XRD 图稿 PNG/JPG/TIFF、2θ–强度数据 `.xy/.txt/.csv/.dat`、论文 PDF）由
`case.json` 指定路径，通常在 `/input/` 下。**必须先读实际文件内容，禁止仅凭文件名
或领域标签脑补峰位、物相、卡号、hkl、单位。** PDF 无文本层时用 pdftotext/OCR，并
在 sources 标注识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`（含
`result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：包含 `case_id`（缺失填 `unknown`）与题目
`output_contract` 的**全部字段**（原样回填，缺值给 `null`/`[]`，不改名、不删未知键），
并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error|ok",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true,
                             "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600,
                    "height_px": 1000, "dpi": 192, "color_space": "RGB",
                    "font_check": "rasterized", "tool": "rsvg-convert", "note": ""}],
  "provenance": [{"element": "c1", "kind": "curve", "evidence_id": "ev_001",
                  "source_ref": "sample.xy", "mapping": "curve", "version": "v1",
                  "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "peak", "claim": "25.0° 峰",
                    "source_ref": "sample.xy", "locator": {"page": 1, "anchor": "line 3"},
                    "quote": "25.0 320", "status": "confirmed", "basis": "data",
                    "maps_to": ["c1"], "notes": ""}],
  "sources": [{"ref": "sample.xy", "path": "/input/sample.xy", "locator": "whole file",
               "used_for": "曲线与峰位"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "limitations": [{"id": "", "scope": "", "claim": "", "reason": "", "impact": "",
                   "mitigation": "", "evidence_status": "not_reported"}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义见 `references/contract-checklist.md`，XRD 检查规则见
`references/xrd-checklist.md`。各数组为空时必须在对应字段或 `uncertainty` 中说明
原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 自查 | 3–7 min | ≤20 | 实际材料 → inspection_report + evidence_map + limitations |
| 2 修复成图 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **自查**：`python -B scripts/main.py inspect ...` 发现材料、抽取 PDF 文本与数值列，
   写 `/app/work/inspection_report.json`；随后逐项过 `references/xrd-checklist.md`，
   写 `/app/work/evidence_map.json`（每条含 locator + 逐字 quote）与
   `/app/work/figure_spec.json`，把来源写回 result.json 的 provenance/sources。
3. **成图**：`python -B scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python -B scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python -B scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --work /app/work`，
   逐条过 §7 清单，修复峰位/单位/图例不一致，补 limitations，置 status。

## 5. 证据溯源与不确定性格局（本版侧重点）

每个关键结论/数值/图元都必须能指回材料逐字片段：

- `evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文/数据行）；
  缺任一者 validate 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、
  `not_reported`（材料未记载，用于显式负向核验「无卡号/无 hkl/无单位」）。
- **limitations 是第一公民**：无法核验的峰位、物相、卡号、hkl、单位，都写结构化
  `limitations` 条目（`scope/claim/reason/impact/mitigation/evidence_status`），
  缺数据不编造、不静默省略、不冒充完成。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据可机器复核；`basis="ocr"` 时 sources 标「OCR 识别，需人工复核」。

## 6. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，并在 sources 标注「OCR 识别，需人工复核」。
- 缺渲染器 → 保留 SVG 源文件，export_files 记 `status=failed` + reason，status=partial，
  不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty/limitations；不确定的峰位、物相、卡号不画或不标，
  绝不编造。
- 坏 JSON/坏编码/超限文件 → 捕获记录到 errors/degradations，继续处理其余材料。
- 所有局限写入 `limitations`、`uncertainty` 与 `change_log`；不伪造评测分数与运行结果。

## 7. 自检清单（逐条勾选，对应评分维度）

见 `references/contract-checklist.md` 第 3 节；交付前运行
`python -B scripts/selftest.py`（退出码 0 为通过）。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py inspect --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python -B scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python -B scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python -B scripts/main.py merge --result <result.json> --evidence <evidence_map.json> --spec <figure_spec.json> --work <dir>`

## 9. 边界

- 一个 Skill 只解决一类任务：XRD 图稿自查与修复；不做通用绘图引擎。
- 没有真实材料时输出「材料不足/not_reported」，不用示例填充。
- 交付前在一个不属于作者的环境（不同机器/Python 版本）里跑一遍 selftest.py。
