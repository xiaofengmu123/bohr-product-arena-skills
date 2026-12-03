---
name: curve-digitizer
description: 从科研曲线图（位图/PDF 截图）恢复底层数据点并生成可编辑重绘图：坐标轴标定（线性/对数）、逐曲线像素采样、误差传播、CSV/JSON 数据交付、确定性 SVG 重绘与 PNG/PDF 导出、逐点溯源自检。适用于折线图、散点图、含误差棒或多面板的科研曲线数字化；不用于纯示意图布局、统计检验或艺术插画。
version: 1.0.0
---

# 曲线图数据恢复与可编辑重绘（curve-digitizer）

## 1. 角色与适用场景

负责「曲线图片 → 结构化数据 → 可编辑重绘图」的完整链路：标定坐标轴、按曲线
采样像素点、把像素坐标换算为数据坐标并传播读数误差、交付可编辑 CSV/JSON 数据
与矢量 SVG，再导出 PNG/PDF。适用：论文折线图/散点图/剂量响应曲线的数据恢复、
误差棒与多面板图、图例驱动的重绘。

不适用：统计计算与检验、示意图/流程图布局、海报美化、论文正文写作。判定成功
不看美观，看三点可检验标准：① 每条曲线、每个采样点都能指回图像区域与读数
（locator + 逐字 quote）；② 图例、颜色、线型、坐标轴与采样数据同源一致，改
数据重跑 render 可重绘；③ 交付物同时含可编辑数据与矢量源文件、合规导出件。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（曲线图片 PNG/JPG/TIFF/PDF 等）由 case.json 指定路径，通常在 `/input/`
下。**必须先读实际文件内容，禁止仅凭文件名脑补曲线、坐标范围、刻度、单位或
图例。** 图像坐标系以左上角为原点、x 向右、y 向下。工作目录 `/app/work/`，
最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 case.json `output_contract` 的
全部键**（缺值先置 null、不改名、不删未知键），并增补本包字段：`case_id`、
`status`、`primary_outputs`、`editable_source_files`、`export_files`、
`calibration`、`series`、`provenance`、`evidence_map`、`sources`、
`uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、
`runtime`。完整 schema 与字段语义见 `references/contract-checklist.md`；各数组
为空必须在对应字段或 `uncertainty` 说明，不得静默省略。主产物：

- `recovered_data.csv` / `recovered_data.json`：可编辑数据（逐点 x/y/u_x/u_y）。
- `figure.svg`：可编辑矢量重绘图（曲线、图例、坐标轴均为矢量文本）。
- `figure.png` / `figure.pdf`：导出件（无渲染器时保留 SVG 并诚实标注失败）。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分五阶段；任何阶段不等收尾才写文件。**前
3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 输入 → 输出 |
|-|-|-|
| 0 骨架 | 0–3 min | case.json+task.md → result.json(partial) |
| 1 标定 | 3–7 min | 读图 → 轴标定 calibration → figure_spec.json |
| 2 采样 | 7–10 min | 逐曲线像素采样 → figure_spec.json 增补 series |
| 3 成图导出 | 10–13 min | spec → recovered_data.json → SVG/CSV → PNG/PDF |
| 4 复核收尾 | 13–15 min | 产物+清单 → validate → 修复 → 终版 result.json |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output
   --work /app/work`。读不到输入也要先写 `status=partial/failed` 骨架。
2. **标定坐标轴**：读实际图像，判定每个面板轴的线性/对数、`p0/p1/v0/v1`、
   标签与单位，写 `/app/work/figure_spec.json` 的 `calibration`；用
   `python scripts/main.py calibrate --spec /app/work/figure_spec.json` 校验并
   预览映射，至少三个已知刻度反算无误才继续。
3. **逐曲线采样**：按 `references/digitization-protocol.md` 采样 `points_px`，
   每条曲线带 label/color/marker/linestyle 与 evidence(locator+quote)。
4. **换算**：`python scripts/main.py transform --spec /app/work/figure_spec.json
   --out /app/work/recovered_data.json`（像素 → 数据坐标 + 误差传播）。
5. **重绘**：`python scripts/main.py render --data /app/work/recovered_data.json
   --svg /app/output/figure.svg --csv /app/output/recovered_data.csv`。
6. **导出**：`python scripts/main.py export --svg /app/output/figure.svg --out
   /app/output --work /app/work`。
7. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json
   --data /app/work/recovered_data.json --work /app/work`，再
   `python scripts/main.py validate --result /app/output/result.json
   --output-dir /app/output`，逐条过 §5 清单，修复曲线方向/图例/单位不一致，
   补 limits，置 status。

## 5. 自检清单（逐条勾选，对应评分维度）

**数据恢复与重绘忠实度**
- [ ] 每条曲线都从原图采样，不套模板数据、不脑补数值
- [ ] 标定点取自已读到的轴刻度，线性/对数判定正确，x/y 轴不倒置
- [ ] 曲线形状、拐点、极值与原图一致；图中不出现材料没有的标签/单位/数值
- [ ] 图例、颜色、标记、线型与采样曲线逐项一致
- [ ] 坐标轴标签、单位、刻度在重绘中保留
- [ ] evidence_map 每条都有 locator + quote，可独立复核

**使用增益**
- [ ] 交付可编辑 CSV/JSON，改动后重跑 render 能重绘
- [ ] 交付矢量 SVG，改文本不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益**
- [ ] 标定模型（线性/对数映射 + 误差传播）在 digitization-protocol 可说明
- [ ] 图例/曲线/坐标轴同源于 series，数据表驱动重绘
- [ ] `python -B scripts/selftest.py` 与 validate 真实运行

**可靠体验**
- [ ] 按本文件步骤可独立完成一次「图 → 数据 → 重绘」
- [ ] 重复运行稳定产出（确定性标定与布局），异常可识别可处置
- [ ] 缺刻度/缺图例/导出失败时如实标注，不编造

**生态贡献**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 标定 schema、CSV 列定义、SVG 图层约定可复用
- [ ] 沉淀可分享协议与清单（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 降级与诚实标注

- 缺图像/无文本层 → 改用 pdftoppm/直接读图，sources 标注识别来源，不伪造。
- 无法标定（无刻度/断裂轴/非等距）→ 交付像素采样，标 `pending_human`，status=
  partial/failed，不伪装成可重绘数据。
- 对数轴 v0/v1 非正、p0==p1 → calibrate 报错，修正标定点后重跑。
- 无 SVG 渲染器 → 保留 SVG 源文件，export_files 记 failed+reason，不伪造 PNG/PDF。
- 误差棒/散点无法可靠读数 → 标 not_reported，不编造上下界。
- 材料缺失或矛盾 → 写 uncertainty；不确定的曲线不画或标「推测」，绝不编造
  基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 7. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py calibrate --spec <figure_spec.json> [--out <校验结果>]`
- `python scripts/main.py transform --spec <figure_spec.json> [--out recovered_data.json]`
- `python scripts/main.py render --data <recovered_data.json> --svg <out.svg> [--csv <out.csv>]`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --data <recovered_data.json>`
- `python -B scripts/selftest.py`

## 8. 边界

一个 Skill 只做「曲线图数字化与重绘」这一件事，不做通用大而全的绘图框架。没有
真实图像时输出「材料不足/无法标定」而不是示例填充；标定不确定时宁可少恢复也不
编造数据。
