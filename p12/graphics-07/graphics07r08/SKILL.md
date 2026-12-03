---
name: fluoromicrograph-composer
description: 从荧光显微成像材料（图像、通道、成像参数与标定元数据）抽取面板、通道、伪彩、比例尺与布局，生成可溯源的分层 SVG 组图并导出 PNG/PDF。本版主线是「评分维度对齐」：把实际效果、使用增益、创新增益、可靠体验、生态贡献五个维度逐条映射到流程步骤与可机器复核的检查项，scorecard 对真实产物写回 selfcheck，不伪造评测分数。适用于荧光显微组图与比例尺、多通道拼图、图版规范化；不用于图像去噪/分割、定量统计与海报美化。
version: 1.0.0
---

# 荧光显微组图与比例尺（fluoromicrograph-composer）

## 1. 角色与适用场景

负责「显微材料 → 可编辑组图 → 合规导出件」完整链路：抽取通道、面板、伪彩、
比例尺与布局，按图面规范生成分层 SVG，导出 PNG/PDF，并完成契约与比例尺自检。
成功不看美观，只看三点可检验标准：① 每个通道、面板、比例尺都能指回材料的
`locator + 逐字 quote`；② 比例尺状态与证据一致，`confirmed` 才标 µm；③ 交付
同时含可编辑 SVG 与真实导出件，缺数据时显式降级而非编造。

不适用：图像去噪/分割、定量统计与方法选择、海报美化、论文正文写作。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料（图像、PDF、元数据表）由 case.json 指定路径，通常在 `/input/` 下。**必须先
读实际文件内容与图像头，禁止仅凭文件名或领域标签脑补通道名、µm 长度、物镜倍率
或像素尺寸。** PDF 无文本层时用 `pdftoppm`+OCR，并在 sources 标注「OCR 识别，
需人工复核」。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：先**原样回填 case.json 的 `output_contract`
全部键**（缺值给 `null`/`[]`，不改名、不删未知键），再增补本 Skill 字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "status": "ok|failed", "tool": "", "reason": "", "width_px": 1600, "height_px": 1000, "dpi": 150, "color_space": "RGB", "font_check": "rasterized"}],
  "provenance": [{"element": "p1", "kind": "panel", "evidence_id": "ev_p1", "source_ref": "img1.png", "mapping": "panel label=A channel=DAPI", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_p1", "claim_kind": "channel", "claim": "...", "source_ref": "case.json", "locator": "case.json#panels", "quote": "逐字原文", "status": "confirmed", "basis": "text", "maps_to": ["p1"], "notes": ""}],
  "sources": [{"ref": "img1.png", "path": "/input/img1.png", "used_for": "荧光显微面板"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "limitations": [{"item": "", "level": "inferred", "detail": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []},
  "output_contract_keys": [],
  "dimension_map": {"D1": {"label": "实际效果", "weight": 40, "checks": ["d1_contract", "d1_figure", "d1_no_fabrication", "d1_evidence_links", "d1_elements"]}},
  "selfcheck": {"ran": true, "dimensions": {"D1": {"passed": 4, "total": 5, "checks": [{"id": "d1_contract", "result": "pass", "evidence": "..."}]}}}
}
```

字段语义与图面规范见 `references/contract-checklist.md`，维度映射见
`references/dimension-map.md`。各数组为空时必须写 `uncertainty` 说明原因，
不得静默省略。

## 4. 评分维度对齐（本版侧重点）

五个评分维度不写成分数预测，而是逐条翻译成流程步骤与机器可复核检查项：

| 维度 | 权重 | 对齐方式 |
|-|-|-|
| 实际效果 | 40 | d1_contract / d1_figure / d1_no_fabrication / d1_evidence_links / d1_elements |
| 使用增益 | 25 | d2_redrawable / d2_editable_svg / d2_change_log |
| 创新增益 | 15 | d3_extraction_documented / d3_spec_driven / d3_validate_ran |
| 可靠体验 | 10 | d4_pipeline_artifacts / d4_deterministic / d4_honest_degradation |
| 生态贡献 | 10 | d5_frontmatter / d5_references / d5_reusable_presets |

`scripts/main.py scorecard` 对真实产物逐项打 `pass/fail/na` 并写回 `selfcheck`；
这只记录「哪些检查通过」，**不伪造评测分数**。完整检查定义见
`references/dimension-map.md`。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段不等收尾才写文件；**前
3 分钟内必须先落盘 `status=partial` 骨架，之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json + sources/uncertainty/limitations |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → scorecard → 终版 result.json(status) |

步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也先写 partial 骨架。
2. **抽取**：`python scripts/main.py extract ...` 发现材料、抽 PDF 文本、读图像头、由结构化字段生成草稿 `figure_spec.json`。随后读实际文本与图像，逐条核对通道、面板编号、伪彩、比例尺 µm/pixel、物镜倍率、布局，写 `evidence_map.json`（locator + 逐字 quote）与 `figure_spec.json`。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与校验**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge ...`；逐条过 §7 清单，修复通道/编号/比例尺不一致，补 limitations；最后 `python scripts/main.py scorecard ...` 写回 selfcheck 并定级 status。

## 6. 证据溯源与比例尺铁律

`evidence_map` 每条必须含 `locator` 与 `quote`，缺一即 validate 报错。`status`
五态：`confirmed`、`inferred`、`pending_human`、`conflict`（两来源不一致都记录）、
`not_reported`。渲染器把 `evidence_id`/`source_ref` 写成 SVG 的
`data-evidence-id`/`data-source-ref`，图元与证据可机器复核；`basis="ocr"` 时
sources 标「OCR，需人工复核」。

**比例尺铁律**：µm 只能来自 `confirmed`（显式 µm/pixel 或物镜倍率+相机像素尺寸）；
仅图像 DPI 时判 `inferred` 并写明 DPI 非采集标定；两者皆无判 `unknown`，只标
`N px (µm unknown)`。**任何情况下不编造 µm、通道名、物镜倍率或像素尺寸。**
冲突不隐藏，缺失写 pending_human 或 not_reported。

## 7. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→spec→SVG→导出」，不是套模板插画（d1_figure）
- [ ] 通道、面板编号、伪彩、方向、层级与来源一致，编号不重不倒置（d1_elements）
- [ ] 图中不出现材料中不存在的通道名/µm 长度/物镜倍率/像素尺寸（d1_no_fabrication）
- [ ] 比例尺状态与证据一致：`confirmed` 才标 µm，否则标 px(µm unknown)（d1_no_fabrication）
- [ ] provenance/evidence_map 每条能定位来源，可独立复核（d1_evidence_links）

**使用增益（25）**
- [ ] 数据改动后能重绘（改 spec 重跑 render，d2_redrawable）
- [ ] 输出可编辑 SVG，改标签/通道名不整张重画（d2_editable_svg）
- [ ] change_log 如实记录人工修改量与返工轮次（d2_change_log）

**创新增益（15）**
- [ ] 图像→通道/比例尺抽取方法可说明（d3_extraction_documented）
- [ ] 结构化字段驱动图例与比例尺重绘，legend/scale 与 panels 同源（d3_spec_driven）
- [ ] 导出前合规检查 validate 真实运行并记录（d3_validate_ran）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图（d4_pipeline_artifacts）
- [ ] 重复运行稳定产出，确定性布局（d4_deterministic）
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造（d4_honest_degradation）

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全（d5_frontmatter / d5_references）
- [ ] 模板/配色/图例/比例尺规范可复用（d5_reusable_presets）
- [ ] 沉淀案例与经验，不预写正式答案

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 8. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，sources 标「OCR 识别，需人工复核」。
- 缺字体 → 找替代并记录替换；无法嵌入则 `font_check="none"` 并写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 `status=failed` + `reason`，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造通道名/µm/物镜倍率/像素尺寸。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 9. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py merge --result <result.json> --evidence <ev.json> --spec <spec.json>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py scorecard --result <result.json> --out <dir> --work <dir>`
- `python -B scripts/selftest.py`

## 10. 边界与维护

一个 Skill 只解决「荧光显微组图与比例尺」一类任务；不做通用大而全画图器。缺真实
材料时输出「材料不足」而非示例填充。发布前在无本项目环境的新机器上重跑
`selftest.py`，确认空目录、坏 JSON、缺渲染器三种情况均不崩溃且如实标注。提交目录
根若需 GitHub 链接，按题面放置 `GITHUB_URL.txt`，但本包不预写正式答案或伪造评测分数。
