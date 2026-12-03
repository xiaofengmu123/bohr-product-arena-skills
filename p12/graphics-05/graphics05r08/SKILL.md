---
name: xrd-figure-rubric
description: >
  科研绘图 Skill：对 XRD（X 射线衍射）图稿做「评分维度对齐」的可溯源自查与修复。
  以唯一真源 RUBRIC 定义实际效果/使用增益/创新增益/可靠体验/生态贡献五个维度及其
  可检验子项，逐条映射到工作流阶段、result.json 证据字段与自检 check_id，并由
  validate/merge 做机器可核的 coverage 检查。产出可编辑分层 SVG、PNG/PDF 导出件与
  诚实标注 limitations/uncertainty 的 result.json。适用于 XRD 衍射谱、多谱叠加、
  PDF 卡线图的检查与修复；不用于 Rietveld 精修、物相定量或非 XRD 图稿美化。
version: 3.0.0
---

# XRD 图稿自查与修复（xrd-figure-rubric）

## 1. 角色与何时使用

负责「案例材料 → 逐项自查 → 有据修复 → 可编辑图稿/导出件 → result.json」的完整链路。
判定成功不看美观，只看三点可检验标准：① 每个检查结论、修复动作、图元都能指回材料的
逐字片段或数据行（locator + quote）；② 坐标轴、单位、峰位、物相标注、PDF 卡号、图例
与数据/原文逐项一致；③ 缺数据、缺软件、无法核验时显式写 `limitations`/`uncertainty`，
绝不编造峰位、物相、卡号、hkl、单位。

本版侧重点是**评分维度对齐**：`scripts/core.py` 中的 `RUBRIC` 是唯一真源，把五个评分
维度逐条映射到流程与自检项，详见 `references/rubric-mapping.md`。

不适用：Rietveld 精修与物相定量、PDF 卡数据库检索、非 XRD 图稿美化、海报版式。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（全部必填字段定义）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（XRD 数据表 `.csv/.xy/.txt/.dat/.xye/.ras/.asc`、图稿 `.png/.jpg/.tif/.pdf/.svg`、
论文 PDF）由 `case.json` 指定路径，通常在 `/input/` 下。**必须先读实际文件内容，禁止仅凭
文件名脑补峰位、物相、卡号、hkl、单位。** 图片需逐区观察；无文本层或图不清晰时如实标注
「需人工复核」。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。
`--input/--out/--work` 默认 `/input`、`/app/output`、`/app/work`。

## 3. 输出契约（result.json）

必须产出 `/app/output/result.json`：**先原样回填题目 `output_contract` 的全部字段**
（键名不改、未知键不删、缺失值给 `null`/`[]`，写入 `output_contract_filled` 并同步到顶层），
再增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "status": "ok|failed",
                    "width_px": 1600, "height_px": 1000, "dpi": 192, "color_space": "RGB",
                    "font_check": "rasterized-bitmap-partial", "tool": "python-png-fallback",
                    "reason": ""}],
  "sources": [{"ref": "sample.xy", "path": "/input/sample.xy", "locator": "whole file",
               "used_for": "衍射曲线数据"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "limitations": [{"id": "", "scope": "", "claim": "", "reason": "", "impact": "",
                   "mitigation": "", "evidence_status": "not_reported"}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "scaffold|inspect|render|export|validate|merge", "detail": ""}],
  "provenance": [], "evidence_map": [],
  "findings": [], "fixes": [],
  "plan": {"path": "plan.json", "schema": "xrd-audit-plan/1.0"},
  "figure_model": {"path": "figure_model.json", "schema": "xrd-figure-model/1.0",
                   "series_count": 1, "peak_count": 0, "legend_items": 1, "reference_tick_count": 0},
  "rubric": { "...RUBRIC 副本..." },
  "rubric_coverage": [{ "id": "effect", "covered": 6, "total": 6, "ratio": 1.0, "criteria": [] }],
  "contract": { "...output_contract 原样副本..." },
  "output_contract_filled": {},
  "runtime": {"started_at": "ISO8601", "case_keys": [],
              "determinism": {"guarantee": "content-stable-except-time"},
              "validation": {"ran": true, "ok": true}}
}
```

字段语义见 `references/rubric-mapping.md`；XRD 检查规则见 `references/xrd-checklist.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial）与 `plan.json`，之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 | 对应评分维度 |
|-|-|-|-|-|
| P0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + plan.json + rubric.json | 可靠体验 |
| P1 自查 | 3–7 min | ≤20 | 实际材料 → figure_model + evidence_map + findings | 实际效果 |
| P2 修复导出 | 7–12 min | ≤20 | figure_model → figure.svg → PNG/PDF | 实际效果 + 使用增益 |
| P3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → validate/merge → 终版 result.json | 创新 + 生态 |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架；该命令把 `output_contract` 全字段回填并写入 RUBRIC。
2. **自查建模**：`python -B scripts/main.py inspect ...` 发现材料、解析数据表、写
   `/app/work/figure_model.json` 与 `extraction_report.json`；随后读实际图稿/数据，补系列、峰、
   标注、图例，每条写 `/app/work/evidence_map.json`（locator + 逐字 quote），并
   `python -B scripts/main.py check --model /app/work/figure_model.json --out /app/work`
   生成 findings（每条规则都记录，pass 也记录）。
3. **修复与渲染**：把有据的修复动作写回 figure_model，再
   `python -B scripts/main.py render --model /app/work/figure_model.json --svg /app/output/figure.svg --work /app/work`。
4. **导出与自检**：`python -B scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output --work /app/work`
   （写 `validation_report.json`）。
5. **合并收尾**：`python -B scripts/main.py merge --result /app/output/result.json --work /app/work --output-dir /app/output`，
   合并 evidence/findings/export，重算 `rubric_coverage`，逐条过 §5 清单，补 limitations，置 status。

## 5. 评分维度对齐与自检清单（本版侧重点）

五个评分维度、权重、证据字段与自检项由 `core.py::RUBRIC` 唯一定义，机器可核的
`rubric_coverage` 逐项判定；语义项由人工按 `human_question` 复核。映射表见
`references/rubric-mapping.md`。

**实际效果（40）** — 对应 P1/P2
- [ ] EF-01 走通「材料→自查→修复出图→导出」，不是套模板插画
- [ ] EF-02 每项检查都有记录（findings 覆盖全部规则，pass/error 都留痕）
- [ ] EF-03 轴标目/单位/峰位/图例与来源逐项一致（2θ 不写成 θ，强度单位正确）
- [ ] EF-04 图中不出现材料中不存在的峰位/卡号/hkl/单位
- [ ] EF-05 图元与证据机器互指（SVG 带 data-evidence-id / data-source-ref）
- [ ] EF-06 每条结论可独立复核（evidence_map 每条含 locator + 逐字 quote）

**使用增益（25）** — 对应 P2/P3
- [ ] RE-01 交付可编辑分层 SVG，改标签不整张重画
- [ ] RE-02 数据改动后能重绘（改 figure_model 重跑 render）
- [ ] RE-03 change_log 如实记录操作与返工轮次

**创新增益（15）** — 对应 P0/P2/P3
- [ ] IN-01 评分维度 rubric 机器可核并产出 rubric_coverage
- [ ] IN-02 图例与 series 同源驱动（改数据不改图例代码）
- [ ] IN-03 validate 真实运行且结果被 merge 记录（runtime.validation）

**可靠体验（10）** — 对应 P0–P3
- [ ] RL-01 前 3 分钟先落盘 partial 骨架
- [ ] RL-02 重复运行稳定（确定性约定 + selftest 验证）
- [ ] RL-03 缺数据/导出失败如实标注，不伪造

**生态贡献（10）** — 对应 P1/P3
- [ ] EC-01 输入来源记录完整（sources 非空）
- [ ] EC-02 决策过程可追溯（change_log ≥2 步）
- [ ] EC-03 可复用规则沉淀（RUBRIC/xrd-checklist/figure_model schema 自含）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 证据溯源规范

- `evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文/数据行）；缺任一者 validate 报错。
- `status` 五态：`confirmed`、`inferred`（notes 写推理）、`pending_human`、`conflict`（两来源都记录）、
  `not_reported`（材料未记载，用于显式负向核验「无卡号/无 hkl/无单位」）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，图元与证据可机器复核。
- `basis="ocr"` 时 sources 标注「OCR 识别，需人工复核」。冲突不隐藏；不虚构引用、DOI、数值。

## 7. 降级与诚实标注

- 缺数据表、只有图片 → `series[].data_source="image_only"`、`points=[]`，`uncertainty` 写明数值不可重算。
- 缺渲染器 → 保留 SVG 源文件，先走纯 Python PNG fallback（位图字体有限），PDF 失败记 `failed+reason`，不伪造。
- 坏 JSON/坏编码/超 2MB 文件 → 捕获记 `errors`/`degradations`，继续处理其余材料。
- 材料缺失或矛盾 → 写 `uncertainty`/`limitations`；不确定的峰不标 (hkl) 或标「推测」，绝不编造。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本与参考

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用，缺则降级）：

- `python -B scripts/main.py scaffold|inspect|check|render|export|validate|merge ...`
- `python -B scripts/main.py --help`（退出码 0）
- `python -B scripts/selftest.py`（合成案例走通全链路 + 空输入/坏 JSON 降级 + 确定性）

参考：`references/rubric-mapping.md`（评分维度对齐与字段语义）、
`references/xrd-checklist.md`（XRD 检查规则与修复映射）。

## 9. 边界

- 一个 Skill 只解决 XRD 图稿自查与修复一类任务，不追求通用绘图引擎。
- 没有真实材料时输出「材料不足/not_reported」，不用示例填充；不预写正式测试产物。
- 交付前在一个不属于作者的环境（不同机器/Python 版本）里跑一遍 selftest.py。
