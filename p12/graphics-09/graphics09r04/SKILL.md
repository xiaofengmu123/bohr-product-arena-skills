---
name: sci-curve-digitizer
description: 从科研曲线图片（栅格图/可栅格化 PDF）恢复曲线数据并重绘为可编辑分层 SVG，含坐标标定、颜色追踪、逐点不确定性估计、证据溯源与 PNG/PDF 导出。核心强化点是「降级与不确定性显式化」：轴范围/标度/单位读数分级（confirmed/inferred/unknown/not_reported），每个数据点带 ux/uy 误差，缺数据不编造。适用于曲线数字化、图表数据提取与可编辑重绘；不用于统计建模、海报美化或论文正文写作。
version: 1.0.0
---

# 曲线图片数据恢复与可编辑重绘（sci-curve-digitizer）

## 1. 角色与何时使用

把一张科研曲线图（论文截图、扫描图、示意图）变成「可复核的恢复数据 + 可编辑
重绘图」：识别坐标轴与标度、标定像素↔数据映射、追踪曲线得到 (x,y) 数据点、
给每点不确定性，再用标准库渲染器生成分层可编辑 SVG，并导出 PNG/PDF。

适用：曲线数字化、从图中提取数据、图表可编辑重绘、滞回/多值曲线追踪。
不适用：统计建模与数值计算、海报/封面美化、论文正文写作、需要真实实验测量的
场景（本包只恢复「图里已有的」数据）。

判定成功不看美观，看三点可检验标准：① 每条曲线、每个坐标范围、单位、标度都能
指回源图像素或图上逐字文本；② 每个数据点带不确定性，且不确定来源可解释；
③ 交付物同时含可编辑源文件（SVG）与恢复数据（JSON/CSV），改 spec 可重绘。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（曲线图片 PNG/JPEG/TIFF，或 PDF）由 case.json 指定，通常在 `/input/` 下。

**必须先看实际图片内容**：轴范围、标度（linear/log）、单位、图例、曲线颜色只能
从图里读，禁止凭文件名或领域标签脑补。视觉观察结果写成 `/app/work/digitize_spec.json`
（见 `references/digitizer-grammar.md`），再由脚本做确定性计算。工作目录
`/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 case.json `output_contract` 的全部键**
（未知键给 `null`/`[]`/`{}`/`0`），并增补 `case_id`、`status`、`sources`、
`uncertainty`、`limitations`、`pending_human`、`change_log` 等扩展字段，结构见
`references/contract-checklist.md`。主产物：

- `recovered_data.json` / `recovered_data.csv`：每点 x,y,ux,uy,px,py（px/py 为源图像素）。
- `figure.svg`：分层可编辑 SVG，曲线组带 `data-evidence-id`/`data-source-ref`。
- `figure.png` / `figure.pdf`：外部渲染器导出；失败时记 `status=failed`+reason，不伪造。

## 4. 执行流程与预算

总预算 **900 秒、64 次模型请求**。分四阶段；**前 3 分钟内必须先落盘一版
`result.json`（status=partial），之后只做增量改进**，绝不等到收尾才写。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) |
| 1 观察标定 | 3–7 min | ≤22 | 实际图片 → digitize_spec.json + calibration.json |
| 2 追踪重绘 | 7–12 min | ≤20 | spec + 图片 → recovered_data + figure.svg → PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤14 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用，均纯标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读不到输入也先写 `status=partial/failed` 骨架。
2. **发现材料**：`python scripts/main.py ingest ...` 解析图片头（宽高/位深/DPI），
   写 `/app/work/extraction_report.json`；PDF 标 `rasterize_needed`（pdftoppm 转 PNG）。
3. **视觉观察**：Agent 读图，写 `/app/work/digitize_spec.json`（轴范围、标度、
   单位、锚点、曲线颜色/bbox/label）。不得猜标度；读不清标 `scale=unknown`。
4. **标定**：`python scripts/main.py calibrate --spec ...` 算轴映射、残差、置信分级，
   写 `/app/work/calibration.json`。
5. **追踪**：`python scripts/main.py trace --spec ... --image <png>` 颜色采样或显式点
   → `/app/output/recovered_data.{json,csv}`（含逐点不确定性）。
6. **重绘**：`python scripts/main.py render --spec ... --data ... --svg /app/output/figure.svg`。
7. **导出与自检**：`python scripts/main.py export ...`；再
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
8. **合并收尾**：`python scripts/main.py merge ...`，逐条过 §5 清单，补 limitations，置 status。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「图片→标定→恢复数据→可编辑重绘→导出」，非套模板
- [ ] 轴范围、标度、方向与源图一致（y 轴不倒置、log 不误判为 linear）
- [ ] 图中不出现源图没有的曲线/坐标范围/单位/刻度
- [ ] 图例 label 与曲线 label 同源，逐字来自原图
- [ ] 每点含 ux/uy，标定残差与量化误差有据
- [ ] evidence_map/provenance 每条可定位到像素或图上文本

**使用增益（25）**
- [ ] 改 spec 重跑 render 即重绘，同 spec 字节一致（确定性，无随机源）
- [ ] 输出可编辑 SVG，改标签/曲线不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 视觉观察→digitize_spec.json 的抽取方法可说明（digitizer-grammar）
- [ ] 逐点不确定性模型（量化 + 标定残差）真实计算
- [ ] validate 真实运行（契约回填、evidence locator+quote、产物一致性）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次数字化
- [ ] 空输入/坏 JSON/坏图片/缺渲染器均受控降级不崩溃
- [ ] 缺数据/缺字体/导出失败如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 标定/追踪/不确定性/降级规范可复用
- [ ] 沉淀案例与经验，不预写正式答案

## 6. 降级策略（本版侧重点：降级与不确定性显式化）

- **轴读数分级**：`confirmed`（≥2 锚点且残差达标）、`inferred`（残差超差或纯视觉）、
  `unknown`（锚点不足/标度不明）、`not_reported`（图未记载）。非 confirmed 一律写
  `uncertainty` 与 `limitations`，并说明对恢复值的影响。
- **逐点不确定性**：`u = sqrt(量化误差² + 标定残差²)`；这覆盖像素级误差，但不覆盖
  系统性读错轴，后者必须单独写入 `uncertainty`/`limitations`，不得混进 `u`。
- **缺数据不编造**：颜色追踪无命中 → 曲线 `trace="empty"`，不补点；读不清单位/标度
  → 标 `unknown`/`not_reported`，不脑补；OCR/视觉读数标「需人工复核」。
- **缺软件**：无渲染器（rsvg-convert/inkscape/magick/cairosvg）→ 保留 SVG，
  `export_files` 记 `status=failed`+reason，`status=partial`；缺字体 → SVG 文本仍可编辑，
  记 degradation。JPEG/TIFF 无像素解码 → 用显式点或转 PNG，不伪造。
- 所有 limitations 同时写 `change_log`；不伪造评测分数、运行结果、DOI 或数值。

## 7. 脚本

从 Skill 根目录用相对路径调用，全部只用 Python 标准库（外部渲染器经 subprocess）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py ingest   --input /input --out /app/output --work /app/work`
- `python scripts/main.py calibrate --spec /app/work/digitize_spec.json --work /app/work --out /app/output`
- `python scripts/main.py trace --spec /app/work/digitize_spec.json --image <png> --work /app/work --out /app/output`
- `python scripts/main.py render --spec /app/work/digitize_spec.json --data /app/output/recovered_data.json --svg /app/output/figure.svg`
- `python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`
- `python scripts/main.py merge --result /app/output/result.json --spec ... --data ... --calibration ... --work /app/work`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python scripts/main.py run --input /input --out /app/output --work /app/work`（一键，单步失败继续）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为 ALL PASS）。
