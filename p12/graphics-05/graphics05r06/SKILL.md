---
name: xrd-figure-audit
description: >
  XRD 衍射图稿「自查—定位—修复—复核」Skill：从案例材料抽取图元模型与证据，
  按 XRD 规范核验轴标目、单位、峰位、(hkl) 标注、标准卡片刻度与图例，生成可溯源、
  可编辑的分层 SVG 并导出 PNG/PDF，产出满足题目 output_contract 的 result.json。
  核心设计为中间表示与可复核：plan.json（检查计划）→ figure_model.json（图元模型）
  → findings/fixes（缺陷与修复）逐层留痕，每条科学结论带 locator 与逐字 quote。
  适用于 XRD/衍射图谱的规范化自查与重绘；不用于精修计算、物相定量或论文正文写作。
version: 2.0.0
---

# XRD 图稿自查与修复（xrd-figure-audit）

## 1. 角色与适用场景

负责「案例材料 → 图元模型 → 合规修复件 → result.json」的完整链路。判定成功不靠
美观，而靠三点可检验标准：① 每条图元、峰位、标注、单位都能指回材料中的逐字片段
（locator + quote）；② 轴标目、单位、(hkl)、图例与所依据数据逐项一致，改数据后可
重绘；③ 交付物同时含可编辑源文件与可打开使用的导出件，且 result.json 回填题目
`output_contract` 的全部字段。

适用：XRD 衍射图（单相/多相、对比谱、带标准卡片刻度）的规范检查与修复重绘。
不适用：Rietveld 精修、物相定量、峰拟合的数值计算，海报美化与论文正文写作。
判断方法选择时，凡涉及数值结论均以材料逐字内容为准，禁止仅凭领域常识脑补
峰位、晶面指数、PDF 卡片号、浓度或单位。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（含全部
  必填字段定义）、可能的评分/约束说明。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（XRD 数据表 `.csv/.xy/.txt`、图稿图片 `.png/.jpg/.tif`、文字描述
`.md/.json` 等）由 case.json 指定路径，通常在 `/input/` 下。**必须先读实际文件内容，
禁止仅凭文件名脑补峰位、相、卡片号或单位。** 图片需用视觉工具逐区观察；无文本层
或图片不清晰时如实标注「需人工复核」。工作目录 `/app/work/`，最终产物写
`/app/output/`（含 result.json）。`--input/--out/--work` 默认分别为
`/input`、`/app/output`、`/app/work`，本地自测可用相对目录覆盖。

## 3. 输出契约（result.json）

必须产出 `/app/output/result.json`：**先原样回填题目 `output_contract` 的全部字段**
（键名不改、未知键不删、缺失值给 `null` 或 `[]`），再增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "vector", "tool": "rsvg-convert",
     "note": ""}
  ],
  "sources": [{"ref": "sample.xy", "path": "/input/sample.xy", "locator": "L3-5",
               "used_for": "衍射曲线数据"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "plan": {"path": "plan.json", "steps": [], "schema": "xrd-audit-plan/1.0"},
  "figure_model": {"path": "figure_model.json", "schema": "xrd-figure-model/1.0"},
  "provenance": [], "evidence_map": [],
  "findings": [], "fixes": [],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

数组为空时必须在 `uncertainty` 或 `degradations` 中说明原因，不得静默省略。
中间产物的字段语义与 XRD 检查规则见 `references/contract-checklist.md` 与
`references/xrd-checklist.md`。

## 4. 中间表示与可复核（本版核心设计）

区别于「直接看图改图」的流程，本包强制经过三层结构化中间产物，使每一步决策可被
机器与人工独立复核：

1. **`plan.json`（检查计划）**：由 case.json 与 task.md 归纳出的逐条检查/修复步骤，
   每条含 `step_id`、`action`、`target`、`rule`、`status`。未执行的步骤不得标
   `done`；计划与结果不一致即视为未复核。
2. **`figure_model.json`（图元模型）**：结构化描述坐标轴、系列、峰、标准卡片刻度、
   图例、标注，字段见 `references/contract-checklist.md`。渲染器只消费该模型，改模型
   重跑 `render` 即可重绘，保证「数据/标注改动可重绘」。
3. **`findings` / `fixes`（缺陷与修复）**：每条 finding 记录缺陷类型、证据引用、
   严重度；每条 fix 记录对 finding 的修复动作、修改前后值。修复不写「已全部完成」
   而写实际改动，未修复的缺陷保留在 `pending_human`。

三者与 `evidence_map` 互指：`figure_model` 中每个图元带 `evidence_id`，`findings`
带 `fix_id` 或 `pending_human` 标记。脚本 `check` 会对模型做确定性规则核验并把结果
写回 `findings`；语义层判断（如峰归属、相识别）由 Agent 读材料后以 locator+quote 补写。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。**前 3 分钟
内必须先落盘一版 `result.json`（status=partial）与 `plan.json`，之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + plan.json |
| 1 检查 | 3–8 min | ≤20 | 实际材料 → figure_model.json + evidence_map.json + findings |
| 2 修复导出 | 8–12 min | ≤20 | figure_model.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架与可执行计划。
2. **发现与建模**：`python scripts/main.py inspect ...` 发现材料、抽取数据表/文本，
   写 `/app/work/figure_model.json` 与 `/app/work/extraction_report.json`；随后读实际
   图稿/数据，补全模型中的系列、峰、标注，每条写入 `/app/work/evidence_map.json`
   （locator + 逐字 quote），并运行 `python scripts/main.py check --model ... --out /app/work`
   生成确定性 findings。
3. **修复与渲染**：把修复动作写回 figure_model 后
   `python scripts/main.py render --model /app/work/figure_model.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --work /app/work`，
   逐条过 §6 清单，修复轴标目/单位/峰标注/图例不一致，补 limits，置 status。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料 → 图元模型 → 修复图稿」，不是套模板插画
- [ ] 轴标目、单位、峰位、(hkl)、图例与来源逐项一致（2θ 不写成 θ，强度单位正确）
- [ ] 图中不出现材料中不存在的峰位/卡片号/物相/单位
- [ ] 标准卡片刻度以竖线置于实验谱下方，位置对应 2θ 轴，不画成连续曲线
- [ ] 覆盖轴、单位、峰标注、图例、卡片引用、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源（locator + 逐字 quote），可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 figure_model 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] plan.json → figure_model.json → findings/fixes 三层中间表示可复核
- [ ] 数据表驱动重绘与图例同源（legend 与 series/peaks 由同一模型生成）
- [ ] 导出前 `validate` 真实运行并返回 issues/warnings

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性布局，无随机数）
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] XRD 检查规则、图元模型 schema、导出预设可复用（见 references/）
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺数据表、只有图片 → 模型 `series[].data_source="image_only"`，无法重算数值时在
  `uncertainty` 写「数值需人工复核」，仍可输出修复后的标注版 SVG。
- 图片无文本层/不清晰 → 标注识别来源为「OCR/视觉，需人工复核」，不伪造峰位。
- 缺字体 → 用系统通用衬线/无衬线字体，`export_files[].font_check` 记录 `vector`
  或 `rasterized`；无法嵌入则如实写 `font_check="none"`。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 `failed+reason`，status=partial，
  不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定的峰不标 (hkl) 或标「推测」，绝不编造
  峰位、卡片号、物相与单位；矛盾两处都记录并标 `source_conflict`。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本与参考

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold|inspect|check|render|export|validate|merge ...`
- `python scripts/main.py --help`（退出码 0）
- `python -B scripts/selftest.py`（自测：合成案例走通全链路）

规则与契约：`references/xrd-checklist.md`（XRD 检查项与修复映射）、
`references/contract-checklist.md`（result.json 与 figure_model.json 字段语义）。
