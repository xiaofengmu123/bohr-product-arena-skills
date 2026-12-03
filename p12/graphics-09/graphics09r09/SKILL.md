---
name: sci-curve-digitizer
description: 从曲线图片（折线/散点/多曲线科研图）定位坐标系、标定数据坐标、追踪曲线并恢复为数据点，输出可编辑 SVG 重绘件、数据 CSV 与可复跑绘图脚本，并完成溯源与误差自检。用于曲线图片的数据恢复与可编辑重绘；不用于统计推断、模型拟合选择或版式美化。
version: 2.0.0
---

# 曲线图片数据恢复与可编辑重绘（sci-curve-digitizer）

## 1. 角色与何时使用

负责「曲线图片 → 数据点 → 可编辑重绘件」完整链路：坐标系标定、曲线追踪、
数据恢复、SVG/CSV/脚本交付、误差与溯源自检。

适用：折线图、散点图、多曲线图、线性/对数坐标科研图的曲线数据提取与重绘。
不适用：统计推断与拟合模型选择、艺术美化、海报版式、表格数值统计。

成功判据（可检验）：① 恢复的数据点与源图逐点一致，标定残差与追踪误差有界并
记录；② 重绘件可编辑（分层 SVG）且可复跑（plot.py 只读 CSV，改数据可重跑）；
③ 每个数值/图元/标定参数可溯源（locator + quote 或像素坐标），误差与缺失如实标注。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：case_id、任务说明、材料路径、output_contract。
- `/input/task.md`：题目总体要求与评分维度。

材料（PNG/JPG/PDF 曲线图、数据表、说明文字）路径由 case.json 指定，通常在
`/input/` 下。**必须读实际文件内容，禁止凭文件名或领域标签脑补曲线数、坐标
范围、单位、图例或刻度。** 工作目录 `/app/work/`，最终产物写 `/app/output/`
（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：

- **完整回填 case.json 的 output_contract 全部键**（缺值给 `null`/`[]`，不改名、
  不删未知键）；
- 增补通用字段：`case_id`、`status`、`primary_outputs`、`editable_source_files`、
  `export_files`、`data_files`、`provenance`、`evidence_map`、`sources`、
  `uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence",
  "primary_outputs": [{"path": "curve.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "curve.svg", "kind": "svg", "layers": true,
                             "editable_text": true, "note": ""}],
  "export_files": [{"path": "curve.png", "format": "png", "width_px": 1600,
                    "height_px": 1000, "dpi": 200, "note": ""}],
  "data_files": [{"path": "points.csv", "kind": "csv", "columns": ["curve_id","x","y"]}],
  "provenance": [{"element": "c1", "kind": "curve", "source_ref": "fig.png",
                  "mapping": "pixel->data", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim": "...", "source_ref": "fig.png",
                    "locator": {"page": 1, "anchor": "axis-ticks"}, "quote": "原文",
                    "status": "confirmed", "maps_to": ["c1"]}],
  "sources": [], "uncertainty": [], "pending_human": [], "errors": [],
  "degradations": [], "change_log": [], "runtime": {"started_at": "ISO8601"}
}
```

各数组为空时必须在 uncertainty 中说明原因，不得静默省略。字段语义与算法见
`references/method.md`，验收标准见 `references/checklist.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**；分四阶段，任何阶段不等收尾才写文件。
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial) + material_index |
| 1 标定追踪 | 3–9 min | ≤28 | 材料 → calibration.json + points.csv + evidence 增量 |
| 2 重绘导出 | 9–13 min | ≤18 | points.csv → curve.svg + plot.py → PNG/PDF → validate |
| 3 复核收尾 | 13–15 min | ≤10 | 产物 + 清单 → 修复 → merge → 终版 result.json |

步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/insufficient_evidence` 骨架。
2. **发现材料**：`python scripts/main.py discover ...` 扫描并读取图像尺寸/可解码性，
   写 `/app/work/material_index.json`。
3. **标定与追踪**：读实际图像，按 references/method.md 做轴系标定（刻度→像素→数据
   映射，记残差）与按颜色分层的曲线追踪，写 `/app/work/calibration.json` 与
   `/app/work/points.csv`；每条标定/文本证据写 evidence_map（locator + quote）。
4. **生成源文件**：写分层 `curve.svg`、只读 CSV 的 `plot.py`、导出 PNG/PDF。
5. **合并与自检**：`python scripts/main.py merge --result /app/output/result.json
   --deliverables /app/work/deliverables.json`；再 `python scripts/main.py validate
   --result /app/output/result.json --output-dir /app/output`（退出码 0 通过）。
6. **收尾**：逐条过 §6 清单，修复方向/尺度/图例不一致，补 limits，置 status。
   开发期先跑 `python -B scripts/selftest.py`。

## 5. 数据恢复方法（可说明）

- **轴系标定**：定位绘图框与刻度 → 读刻度标签得数据范围与单位 → 判线性/对数 →
  用刻度像素坐标做最小二乘求像素→数据映射（仿射/对数），记录残差 RMS。
- **曲线追踪**：按颜色聚类分割 → 沿 x 排序成有序路径（折返保留分支）→ 映射数据
  坐标 → 按误差阈值抽稀（保留形状，记录点数）。
- **溯源**：每个数据点带源图路径与像素坐标；轴标签/图例/单位等文本给 locator +
  逐字 quote；标定角点给像素坐标。细节见 `references/method.md`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「曲线图片→数据点→可编辑重绘」，不是套模板插画
- [ ] 曲线数、方向、尺度、单位、颜色与源图一致（对数≠线性、抑制≠激活）
- [ ] 不出现源图不存在的坐标范围/单位/图例项/曲线
- [ ] 图例、颜色、标记、刻度与数据逐项一致；改 CSV 可重绘
- [ ] 覆盖轴标签、刻度、单位、图例、曲线等必要图面元素
- [ ] provenance/evidence_map 每条可定位到源图，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（plot.py 只读 points.csv，无硬编码）
- [ ] 输出可编辑分层 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 图像→数据恢复方法可说明（references/method.md）
- [ ] 图例与曲线同源（legend 由 curve_id 派生，改数据自动更新）
- [ ] validate 真实运行（校验 SVG/PDF/PNG/CSV 可打开性）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图，脚本相对路径可执行
- [ ] 重复运行稳定产出（固定随机种子、确定性抽稀）
- [ ] 缺数据/缺库/导出失败如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库）、路径、边界、维护信息齐全
- [ ] 标定/抽稀/图例/导出预设可复用，不预写正式答案
- [ ] 沉淀可分享案例与经验（demo 不充当隐藏答案）

## 7. 降级与诚实标注

- 缺刻度/刻度不可辨 → 标定写 uncertainty + pending_human，不置 complete。
- 缺库（无 numpy/matplotlib/PIL）→ PNG/BMP/GIF 用 `main.py pngdecode` 标准库
  退化路径；JPEG/PDF 无法纯标准库解码时如实记 degradation。
- 曲线重叠/遮挡 → uncertainty 记误差上界，不强行分曲线。
- 导出失败 → 保留 SVG/CSV 源文件，export_files 记 failed+reason，status=partial，
  不伪造 PNG/PDF。
- 材料缺失/矛盾 → 写 uncertainty + pending_human；不编造坐标范围、单位、图例、
  数据点、评测分数或运行结果。

## 8. 脚本与文件

- `scripts/main.py`：scaffold / discover / merge / validate / pngdecode，仅标准库。
- `scripts/selftest.py`：空目录、坏 JSON、缺输入、完整契约四态自检，退出码 0 通过。
- `references/method.md`：标定与追踪算法、误差模型、退化路径。
- `references/checklist.md`：验收清单与降级决策表。
