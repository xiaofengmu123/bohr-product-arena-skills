---
name: xrd-figure-auditor
description: XRD 图稿自查与修复：读取 XRD 材料（图稿、数据表、论文），抽取峰位、d 值、hkl、物相、图例与图层结构，按领域规则逐条自查并修复，输出可编辑 SVG 与 PNG/PDF 导出件，同时以 locator+逐字 quote 的证据映射把每条结论与修复动作追溯到来源。适用于粉末/薄膜 XRD 谱图、PDF 卡线叠图与峰标注核对；不用于物相定量精修、Rietveld 计算或统计建模。
version: 3.0.0
---

# XRD 图稿自查与修复（xrd-figure-auditor）

## 1. 角色与适用场景

本 Skill 负责「XRD 材料 → 自查结论 → 修复图稿 → 合规导出」的完整闭环：发现输入材料，
抽取峰位、面间距 d、米勒指数 hkl、物相与 PDF 卡号、曲线/图例/图层信息，按 XRD 领域规则
逐条核查（轴与单位、峰与标注、物相与卡线、叠图层级、数据完整性、导出参数），对确认问题
给出修复动作并重新成图，交付可编辑源文件、导出件与 result.json。判定成功看三点可检验标准：
① 每条结论、问题与修复动作都能以 locator+逐字 quote 指回材料或金标准；② 图中峰位、d 值、
hkl、图例、坐标与所依据数据逐项一致，改数据后可重绘；③ 交付物同时含可编辑源文件与
可打开的导出件，且 result.json 满足案例 output_contract。不用于统计建模、物相定量精修、
海报美化或论文正文写作。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、输出约束（`output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。

材料（图稿、数据表、论文 PDF、草图）由 case.json 指定路径，通常在 `/input/` 下。
**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补峰位、d 值、hkl、物相、浓度或单位。**
PDF 无文本层时用 pdftoppm/OCR 并如实标注识别来源。工作目录 `/app/work/`，最终产物写
`/app/output/`（含 result.json）。所有脚本支持 `--input/--out/--work` 覆盖默认值，便于自检。

## 3. 输出契约

必须产出 `/app/output/result.json`：先**原样回填** case.json 中 `output_contract` 的全部字段
（缺值填 `null`/`[]`，不改名、不删未知键），再增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "output_contract": {"<题目字段>": null},
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true,
                             "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600,
                    "height_px": 1000, "dpi": 300, "color_space": "RGB",
                    "font_check": "rasterized", "tool": "stdlib-raster", "note": ""}],
  "audit": {"checks_run": 0, "issues_found": 0, "issues_fixed": 0, "open_issues": 0,
            "rules": []},
  "repair_ledger": [{"issue_id": "iss_001", "action": "relabel", "target": "pk_1",
                     "before": "", "after": "", "evidence_id": "ev_001"}],
  "provenance": [{"element": "pk_1", "kind": "peak_label", "evidence_id": "ev_001",
                  "source_ref": "paper.pdf", "mapping": "2θ=31.7°, d=2.87 Å",
                  "confirmed": true}],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "peak", "claim": "峰 pk_1 的 d 值与 2θ 不一致",
     "subject": "peak@31.7°", "status": "confirmed",
     "observed": {"value": "d=2.82 Å", "basis": "text", "locator": {"file": "paper.pdf", "page": 3, "anchor": "fig 2"}, "quote": "逐字原文"},
     "required": {"rule": "Bragg nλ=2d sinθ", "reference": "λ=1.5406 Å", "value": "d=2.87 Å", "basis": "standard"},
     "decision": {"verdict": "confirmed", "action": "relabel", "confidence": 0.95, "reason": ""},
     "maps_to": ["pk_1"], "notes": ""}
  ],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "locator": "p3", "used_for": "峰标注"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义见 `references/contract-checklist.md`，自查规则见 `references/xrd-check-rules.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取与自查 | 3–7 min | ≤20 | 实际材料 → figure_spec.json + evidence_map.json + audit/issues |
| 2 修复成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **发现材料并抽取**：`python scripts/main.py extract ...`，扫描输入、抽取 PDF 文本/数据表，
   写 `/app/work/extraction_report.json`。随后读实际文本形成核对清单：峰位、d、hkl、物相、
   PDF 卡号、曲线/图例/图层；写成 `/app/work/figure_spec.json`。
3. **自查**：`python scripts/main.py audit --spec /app/work/figure_spec.json --out /app/output`，
   运行领域规则（轴/单位、Bragg 一致性、hkl、图例一致、叠图偏移等），每条问题写
   `/app/work/evidence_map.json` 与 issue 清单。
4. **修复与生成源文件**：按 issue 修补 spec，再 `python scripts/main.py render --spec ... --svg /app/output/figure.svg`。
5. **导出与自检**：`python scripts/main.py export --svg ... --spec ... --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py merge --result ... --evidence ... --spec ... --work /app/work`，
   逐条过 §6 清单，修复峰位/方向/图例不一致，补 limits，置 status。

## 5. 证据溯源规范（本包侧重点）

每个关键结论、数值、问题与修复动作都必须能指回材料逐字片段，`evidence_map` 结构比通用做法更细：

- 每条含 `id`、`claim_kind`、`claim`、`subject`、`status`、`observed`（值 + locator + 逐字 quote + basis）、
  `required`（规则 + 参考值/标准 + basis）、`decision`（verdict + action + confidence + reason）、
  `maps_to`、`notes`。`observed.quote` 与 `observed.locator` 缺任一者，validate 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、`not_reported`（材料未记载，
  用于显式负向核验「无物相/无 hkl/无单位」）。
- `observed.basis` 与 `required.basis` 区分证据来源：`text`（逐字）、`measurement`（数据点算得）、
  `ocr`（识别，标「OCR，需人工复核」）、`standard`（领域金标准）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据可机器复核；冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→自查→修复→导出」，不是套模板插画
- [ ] 每个峰位、d 值、hkl、物相、方向、层级与来源一致（d 与 2θ 满足 Bragg；抑制≠激活类方向错误不出现；卡线不绑主横轴）
- [ ] 图中不出现材料中不存在的峰位/hkl/物相/浓度/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖轴标题、单位、刻度、峰标注、卡线、图例、子图编号等必要图面元素
- [ ] evidence_map 每条都有 locator + 逐字 quote，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log/repair_ledger 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 自查规则以「observed vs required → decision」三栏证据呈现，抽取方法可说明（§5）
- [ ] 峰位/d 值/卡线由同一 spec 驱动重绘，Bragg 一致性机器校验真实运行
- [ ] 导出前 validate 真实运行，问题修复后重跑

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性布局），异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] XRD 规则表、配色/图例规范、导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，并在 sources 标「OCR 识别，需人工复核」。
- 缺外部渲染器（rsvg-convert/inkscape/cairosvg）→ 用纯标准库降级渲染 PNG/PDF 并记录 tool/font_check。
- 缺字体 → 用内置 3×5 点阵或 Symbol 替换，记录替换表；无法嵌入则 font_check="none" 并写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的峰/物相不画或标「推测」，绝不编造峰位/hkl/物相/浓度/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py audit --spec <spec.json> --out <dir>`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --spec <spec.json> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --evidence <ev.json> --spec <spec.json> --work <dir>`

规则与契约详见 `references/`；自检 `python -B scripts/selftest.py`。
