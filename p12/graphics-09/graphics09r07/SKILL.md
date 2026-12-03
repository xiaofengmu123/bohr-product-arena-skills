---
name: curve-digitizer
description: 从科研曲线图（位图/PDF）恢复数据点并生成可编辑分层 SVG、CSV/JSON 与 PNG/PDF 的 Skill；经「提取计划 plan.json → 图模型 figure_model.json」两级中间表示实现可溯源、可重绘、可复核。本版强化鲁棒性：空输入、坏 JSON、缺参数、超大文件均优雅降级不崩溃。适用于曲线图数据恢复与可编辑重绘；不用于统计拟合、海报美化或论文正文写作。
version: 3.0.0
---

# 曲线图数据恢复与可编辑重绘（curve-digitizer）

## 1. 角色与适用场景

把「曲线图片 → 数据点 → 可编辑重绘 → 合规导出」沉淀为可复用 Skill。核心不是画一张好看的图，
而是把曲线**逐点恢复为可复核的数据**，输出可编辑、可重绘的源文件。成功标准三条可检验：
① 每个数据点、标定锚点、图例项都能指回图像像素位置或材料逐字片段；② 数据坐标与像素锚点经双向
映射校验一致（残差已量化）；③ 交付物同时含数据文件、可编辑 SVG 源文件与导出件，改数据后可确定性重绘。

不适用：统计拟合/方法选择、海报封面版式、艺术插画美化、论文正文与文献综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（曲线图 PNG/JPEG、PDF、辅助数据表）由 `case.json` 指定路径，通常在 `/input/` 下。
**必须先读实际文件，禁止仅凭文件名或领域标签脑补名称、浓度、时间点、单位。** PDF 无文本层时用
`pdftoppm` 栅格化，并如实标注识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。
脚本一律从 Skill 根目录用相对路径调用（见第 8 节）。

## 3. 输出契约

必须产出 `/app/output/result.json`，同时满足两点：

1. **原样回填题目 `output_contract` 的全部字段**：缺值给 `null`/`[]`，不改名、不删未知键；
2. **增补本包字段**：`case_id`、`status`、`primary_outputs`、`editable_source_files`、
   `export_files`、`data_files`、`intermediate_artifacts`、`provenance`、`evidence_map`、
   `sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、
   `runtime`、`digitization`、`contract`。

字段语义与中间表示 schema 见 `references/schema.md`。各数组为空时必须在对应字段或
`uncertainty` 中说明原因，不得静默省略。`status` 取值：
`complete | partial | failed | insufficient_evidence | input_error`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；**前 3 分钟内必须先落盘一版
`result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 标定抽取 | 3–7 min | ≤20 | 实际图像 → plan.json + evidence_map.json + 标定锚点 |
| 2 逐点建模 | 7–12 min | ≤20 | 图像读数 → figure_model.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 残差复核 → 修复 → 终版 result.json(status) |

具体步骤：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也必须先写 partial 骨架，确保任何中途异常都不留下空产物。
2. **发现材料**：`python scripts/main.py extract --input /input --out /app/output --work /app/work`，
   读图像宽高与格式，写 `extraction_report.json` 与 `plan.json` 骨架。
3. **写提取计划**：读实际图像，填 `/app/work/plan.json`（轴标定计划、曲线/图例清单），
   写 `/app/work/evidence_map.json`（每条含 `locator` + 逐字 `quote`）。
4. **初始化图模型**：`python scripts/main.py model --init --work /app/work`，再由 plan 逐点填
   `figure_model.json`（标定锚点 + 数据坐标 + 像素锚点）。
5. **生成源文件**：`python scripts/main.py render --work /app/work --out /app/output`，
   产出分层可编辑 `figure.svg`。
6. **导出与自检**：`python scripts/main.py export --work /app/work --out /app/output`；
   再 `python scripts/main.py validate --out /app/output --work /app/work`。
7. **合并收尾**：`python scripts/main.py merge --out /app/output --work /app/work`，
   写数据文件、复制中间产物、逐条过自检清单，修复残差/图例不一致，置 status。

## 5. 证据溯源与残差复核

- `evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文或像素读值描述）；
  缺任一者 `validate` 直接报 issue。
- 证据状态五态：`confirmed` / `inferred`（notes 写推理）/ `pending_human` /
  `conflict`（两来源不一致都记录）/ `not_reported`（显式负向核验）。
- 每个图元带 `data-evidence-id` / `data-source-ref` / `data-point-id`，图元与证据可机器复核。
- `digitization.axis_residuals` 量化「数据坐标 ↔ 像素锚点」双向校验偏差，残差 > 6 px 必须在
  `uncertainty` 说明原因。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「图 → 数据 → 重绘」完整链路
- [ ] 每轴 ≥ 2 个标定锚点且方向正确
- [ ] 每条曲线 ≥ 2 个点，每点有数据坐标与像素锚点
- [ ] 不出现材料中不存在的名称/单位
- [ ] 图例与曲线同源对应，逐字抄录图例文本
- [ ] 轴标题/单位/刻度齐全
- [ ] 标定残差已量化

**使用增益（25）**
- [ ] 改 `figure_model.json` 重跑 `render` 可确定性重绘
- [ ] SVG 分层、文本可编辑
- [ ] `curves.csv/json` 与模型同源
- [ ] `change_log` 如实记录返工轮次

**创新增益（15）**
- [ ] `plan.json` 先于逐点落盘
- [ ] `figure_model.json` 为单一事实源
- [ ] 图元与证据互指可机器复核
- [ ] 残差复核真实运行（非空转）

**可靠体验（10）**
- [ ] 按本文可独立出图
- [ ] 重复运行结果一致（确定性渲染）
- [ ] 空输入/坏 JSON/缺软件如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、边界齐全
- [ ] 中间表示 schema 与导出预设可复用
- [ ] 不预写正式答案

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 case.json/task.md → `status=partial`、`case_id=unknown`，uncertainty 说明。
- 空输入目录 → `status=insufficient_evidence`，退出码 0。
- 坏 JSON/坏编码 → 记录 `errors`/`degradations`，继续处理其余材料。
- 缺 PDF 文本层 → `pdftoppm` 栅格化，sources 标「栅格化，需人工复核」。
- 缺渲染器 → 保留 SVG，`export_files` 记 `failed+reason`，`status=partial`，不伪造 PNG/PDF。
- 材料矛盾/缺失 → 写 uncertainty 或 pending_human；不确定的点标 `origin=derived`，绝不编造。
- 单文件超限（文本 2 MB、图像 200 MB）→ 跳过并写 degradations。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录用相对路径调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py model [--init] --work /app/work [--plan ... --model ...]`
- `python scripts/main.py render --work /app/work --out /app/output [--model ... --svg ...]`
- `python scripts/main.py export --work /app/work --out /app/output [--svg ...]`
- `python scripts/main.py validate --work /app/work --out /app/output [--result ... --model ...]`
- `python scripts/main.py merge --work /app/work --out /app/output [--result ... --model ... --plan ... --evidence ...]`
- `python -B scripts/selftest.py`

缺省值：`--input=/input`、`--out=/app/output`、`--work=/app/work`，缺参数自动兜底。
更细的降级矩阵见 `references/robustness.md`，中间表示 schema 见 `references/schema.md`。
