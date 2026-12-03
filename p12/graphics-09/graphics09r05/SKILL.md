---
name: curve-digitizer
description: 从曲线图片（PNG/PDF/JPEG）自动检测坐标框与刻度，逐曲线恢复数据点（只在有像素支撑处出点、间隙断开不插值），输出可编辑分层 SVG、数据 CSV/JSON、PNG/PDF 与 result.json，并按 case.json 的 output_contract 逐字段原样回填。适用于折线图、散点连线图的数据逆向提取与可编辑重绘；不做统计计算、OCR 语义理解或海报美化。
version: 2.1.0
---

# 曲线图片数据恢复与可编辑重绘（curve-digitizer）

## 1. 角色与何时使用

把「只有一张曲线图的图片」变成「可复核的数据点 + 可编辑的矢量图稿」：
从输入图自动定位坐标框与刻度，逐曲线按颜色追踪像素并映射回数据坐标，
产出分层可编辑 SVG、`recovered_data.csv/json`、PNG/PDF 导出件与 `result.json`。

**何时用**：输入是折线图 / 散点连线图 / 简单机制曲线的位图或 PDF，需要恢复数值并重绘。
**何时不用**：统计建模与误差方法选择、柱状图/热图/三维图、OCR 读轴标签做语义理解、
海报与论文排版美化。成功判据只看三点可检验标准：① 恢复的点都在图像中有像素支撑，
缺口如实断开而非插值伪造；② 每个标定参数与每条曲线都能回溯到 locator + quote；
③ 交付物含可编辑 SVG + 数据文件 + 导出件，且 `result.json` 字段逐一对齐 `output_contract`。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（可能嵌套）。
- `/input/task.md`：题目总体要求、坐标轴范围/单位等文字提示（若有）。
- 曲线图片：由 case.json 指定路径或直接位于 `/input/`（png/jpg/bmp/tif/pdf）。

**必须先读实际文件，禁止凭文件名或领域标签脑补坐标范围、单位或曲线数量。**
PDF 需外部工具栅格化（pdftoppm）后再追踪；无文本层时如实标注来源为 OCR/像素。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`。**核心硬约束**：从 case.json 递归找出
`output_contract`（兼容驼峰/下划线/列表形态），把它的全部键原样回填到 result.json
——不改名、不删未知键、缺值给 `null`/`[]`，并按键名语义映射到实际产物路径
（含 `svg`/`png`/`pdf` 的键填对应文件，含 `csv`/`data` 的键填数据文件，含
`curve`/`plot` 的键填曲线对象）。合约字段外再增补本包标准字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true,
                             "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "note": ""},
                   {"path": "figure.pdf", "format": "pdf", "note": ""}],
  "recovered_data_files": [{"path": "recovered_data.csv", "kind": "csv"},
                           {"path": "recovered_data.json", "kind": "json"}],
  "curves": [{"id": "c1", "color_hex": "#dc2828", "name": "curve_1",
              "n_points": 595, "pixel_points": [[x, y], "..."],
              "data_points": [[x, y], "..."], "coverage": 0.99,
              "multi_valued": false, "evidence_id": "ev_c1"}],
  "calibration": {"frame_px": {"left": 0, "right": 0, "top": 0, "bottom": 0},
                  "limits": {"xmin": 0, "xmax": 1, "ymin": 0, "ymax": 1},
                  "status": "calibrated|relative"},
  "provenance": [{"element": "c1", "kind": "curve", "evidence_id": "ev_c1",
                  "source_ref": "plot.png", "mapping": "data_points[595]=...",
                  "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_c1", "claim_kind": "curve_data", "claim": "...",
                    "source_ref": "plot.png", "locator": {"bbox_px": [x0, y0, x1, y1]},
                    "quote": "连通域 595 像素，颜色 #dc2828",
                    "status": "confirmed", "basis": "pixels", "maps_to": ["c1"]}],
  "sources": [{"ref": "plot.png", "path": "/input/plot.png", "used_for": "曲线数据恢复"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "finished_at": "ISO8601"}
}
```

字段语义与溯源规范见 `references/contract-checklist.md`，追踪算法见
`references/digitization-protocol.md`。空数组不得静默省略，需在 `uncertainty`
中说明原因。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 result.json（status=partial），此后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + 契约字段预留 |
| 1 标定追踪 | 3–7 min | ≤20 | 图片 → calibration.json + curves.json + 来源/不确定项 |
| 2 成图导出 | 7–12 min | ≤20 | curves.json → SVG → PNG/PDF → 数据 CSV/JSON |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本从 Skill 根目录用相对路径调用，只依赖标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed`，并预留 output_contract 全部键。
2. **发现**：`python scripts/main.py discover ...` 列出材料、格式、尺寸、DPI 缺失警告。
3. **标定**：`python scripts/main.py calibrate --image <img> --xmin ... --xmax ... --ymin ... --ymax ... [--logx --logy --xlabel ... --ylabel ... --title ...]`。
   坐标范围优先取 case/task 文字；缺范围时降级为「相对标定」（0..1），绝不伪造数值。
4. **追踪**：`python scripts/main.py digitize --calib <work/calibration.json> [--curve-names ...]`。
   按颜色分离 + 列聚合 + 长间隙分段，写 `curves.json`。
5. **成图**：`python scripts/main.py render --calib ... --curves ... --svg /app/output/figure.svg`，
   原生生成 SVG + PNG + PDF + `recovered_data.csv/json`。
6. **导出增强**（可选）：`python scripts/main.py export --svg ...` 尝试 cairosvg/rsvg-convert 升级。
7. **合并**：`python scripts/main.py merge --result /app/output/result.json --calib ... --curves ...`。
8. **校验**：`python scripts/main.py validate --result ... --output-dir /app/output`。
   交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 5. 数据恢复方法与证据溯源

- **结构线分离**：先把长直横/竖墨迹（坐标轴、网格）标为结构线，再追踪曲线。
  因此黑色曲线不会被误当成坐标轴丢弃；网格/轴与曲线像素不再混同一连通域。
- **颜色分离**：量化背景外墨迹颜色，贪心取互不靠近的种子色，单遍最近邻分桶。
- **诚实缺口**：按 x 列聚合 y，只在有像素支撑的列出点；x 方向长间隙处断成独立段，
  **绝不插值或平滑填补**。多值（环形）曲线在 `multi_valued` 标注，不强行单值化。
- **质量门**（借鉴 DigitizerBench 可信可用率）：每条曲线需 ≥20 点、覆盖率 ≥0.8、
  x 跨度 ≥15% 图宽；不达标写 `uncertainty` 并在 SVG 中如实呈现。
- **证据溯源**：每条曲线的 `evidence_map` 含 `locator`（bbox_px）与 `quote`
  （确定性像素描述）；文字来源（坐标范围/曲线名）的 quote 为逐字原文。缺任一者
  validate 报错。SVG 中曲线 `<path>` 带 `data-curve-id/data-evidence-id/data-source-ref`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「图片→标定→追踪→重绘→导出」，不是套模板插画
- [ ] 每条曲线都有像素支撑，方向/层级与来源一致（上下不倒置、x/y 不互换）
- [ ] 图中不出现材料中不存在的曲线、浓度、时间点、单位
- [ ] 刻度、图例配色与数据表/图面逐项一致
- [ ] 覆盖坐标轴、刻度、轴标签、图例、曲线、数据文件等必要元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 curves.json/limits 重跑 render）
- [ ] 输出可编辑分层 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 结构线分离 + 颜色分离的追踪方法可说明（§5）
- [ ] 坐标范围驱动标定，改 limits 即可重算数据点（不重描点）
- [ ] 导出前 validate 真实运行，产物可打开性被逐项检查

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图（含 selftest 通过）
- [ ] 重复运行稳定产出（确定性布局、固定阈值）
- [ ] 缺数据/缺软件时如实标注，不编造坐标范围或曲线

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] PNG/PDF 原生导出 + 外部渲染器升级路径可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

## 7. 降级与诚实标注

- 缺坐标范围 → 相对标定（0..1），`calibration.status="relative"` 并写 uncertainty。
- PDF 无文本层 → pdftoppm 栅格化后在 sources 标「栅格化自 PDF」；缺 pdftoppm 则失败并保留原因。
- JPEG/PDF 无法原生解码 → 外部工具降级，无工具则 `errors` 记录，不伪造结果。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，status=partial。
- 曲线重叠/多值/覆盖率低 → `uncertainty` 逐条说明，不确定的段不插值，绝不编造数据。
- 所有 limitations 写入 uncertainty 与 change_log；不伪造评测分数与运行结果。

## 8. 脚本与边界

从 Skill 根目录用相对路径调用，全部只用 Python 标准库（外部渲染器经 subprocess）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py discover --input /input --work /app/work`
- `python scripts/main.py calibrate --image <img> [--xmin ... --xmax ... --ymin ... --ymax ...]`
- `python scripts/main.py digitize --calib <calibration.json> [--curve-names a b]`
- `python scripts/main.py render --calib <calib> --curves <curves> --svg <out.svg>`
- `python scripts/main.py merge --result <result.json> --calib <calib> --curves <curves>`
- `python scripts/main.py validate --result <result.json> --output-dir /app/output`
- `python scripts/main.py run --input /input ...`（一键管线，便于空转复现）
- `python -B scripts/selftest.py`（交付前自检，退出码 0）

边界：单图曲线为主；不做 OCR 读轴标签（坐标范围须来自 case/task 或人工提供）、
不做非线性/透视畸变校正、不做柱状图与热图。黑白曲线的颜色分离受限于色差可辨性；
多曲线重叠区归属以「后绘制色覆盖」为默认，均如实写入 uncertainty。
