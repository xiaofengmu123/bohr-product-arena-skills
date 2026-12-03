---
name: sci-figure-reading
description: 科研图表解析 Skill：从论文原图与原表中提取结构化数据——坐标轴类型/刻度/单位判别（线性/对数/双轴，mV 不误读为 V）、像素到数据坐标标定、曲线/数据点/误差线/峰位峰强/显著性标记/比例尺/子图编号还原、图例与系列匹配、表格行列与单元格归属；每条结论回填 locator+quote 逐字证据，未报告与冲突如实标注。适用于科研图表的阅读、数据提取、核验与知识结构化任务。
version: 1.0.0
---

# sci-figure-reading：科研图表解析

## 1. 角色与何时使用

本 Skill 把一张（或一组）科研原图及全部原表解析为可复核的结构化结果：坐标轴与刻度、单位与量级、图例与系列对应、数据点、误差线、峰位与峰强、显著性标记、比例尺、子图编号、图注，以及表格的行列与单元格归属。要求每个数值、每个结论都能回到图面/表格的具体位置与读取依据。

适用：曲线数据提取、光谱峰解析、统计图理解、显微图像比例尺换算、多子图综合、坐标轴与单位判别等阅读题中的解析/提取/问答/核验。
不适用：无需回到图面证据的泛化问答；仅凭图像确定物质组成等超出图面可读范围的推断（此类结论只能标为"合理推断"或"无法确定"，不得写成事实）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`（本次案例任务说明）；科研材料（原图片、原表、PDF、文本）在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名：图片按 PNG/JPEG/GIF/WEBP 魔数识别，PDF 按 `%PDF-` 识别，表格可能是图片、PDF 或文本/CSV/Markdown。
- 必做对象：每例给出的 **1 张原图片**与**全部原表**。正文/图注中提及但未给像素的其他图，明确列入缺口（`not_reported`/`pending_human`），不得构造，也不是隐藏任务。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。case.json 可能缺 `output_contract`：此时缺省契约字段为 `answer`；所有未知键不删除、不改名、不猜值。
- 脚本用相对路径从 Skill 根目录调用（见第 4 节）。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串，来自 case.json；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
- `artifacts`：主产物路径映射（如 `{"report":"report.md","series":"series_1.csv","tables":"tables.csv"}`）；
- `sources`：数组，每项含 `locator`（图/表/子图/系列/点定位，如 `fig1.panel_b.y_axis`、`tab2.r3.c2`）与 `quote`（图面逐字文本或所用刻度锚点值），可加 `page`/`type`；
- `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：数组，列出需人工接管的位置与原因；
- `change_log`：数组，按时间记录每次落盘与改动。

除 result.json 外可产出可编辑产物：`report.md`（人类可读摘要）、`figures.json`（图结构与标定参数）、`series_*.csv`（提取数据，含单位与误差列）、`tables.md/csv`（原表还原）、`calibration.json`（锚点与残差）。`result.json` 为硬性必需。

字段状态四态：`reported`（有证据）/ `not_reported`（图中未给出）/ `source_conflict`（两来源不一致，两项都记录）/ `extraction_failed`（读不出并标原因）。每个数值带单位、精度与误差范围；误差口径写入 `uncertainty` 或字段旁注。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进；任何中途异常都不许留下空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `python3 -B scripts/main.py bootstrap` 写 `/app/output/result.json` 骨架 + `/app/work/manifest.json` |
| 1 读图与读表 | 3–12 min | ≤24 | 原图 + 原表 + 骨架 | 识别坐标轴/刻度/单位、图例系列、数据元素；`figures.json`、`calibration.json`、`series_*.csv`、`tables.csv` 初稿 |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 `output_contract`、回填 locator+quote、`report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | `python3 -B scripts/main.py verify` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，运行 bootstrap 落骨架；空目录/坏 JSON/缺 case.json 自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架。
- 阶段 1：对原图逐项读取——先判轴类型（线性/对数/双轴），再读刻度起点、终点与间隔、单位量级；用 `python3 -B scripts/axis_calibration.py detect-axis` 辅助判别，用 `convert` 由刻度锚点做像素→数据坐标标定（标定后逐点换算，比目测插值更准）。对表格按行列逐格还原，保留表头层级、合并单元格与脚注。
- 阶段 2：按 `output_contract` 逐字段填值，每条结论回填 locator+quote；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- 阶段 3：运行 verify，退出码非 0 时修复后重跑；再运行 `python3 -B scripts/selftest.py` 确认脚本自检通过。重复运行确定性：标定与结构输出无随机成分。

## 5. 读图规范（读得准 / 提得全 / 讲得清 / 交得出）

- **读得准**：先判坐标轴类型——线性、对数（log10）、双轴（左右两套 y 轴分别标定）；判刻度起点/终点/间隔；单位量级按图面逐字读（mV≠V、nm≠μm、log 轴不作线性轴）。不把非数据元素（标题、网格线、水印、插图轴）当数据。
- **提得全**：曲线、数据点、误差线（方向与幅度）、峰位与峰强、显著性标记（`*`/`**`/`***`/`ns` 及比较对象）、比例尺（像素长度↔物理长度）、子图编号（a/b/c 与行列布局）、图例—系列自动匹配。缺失元素如实列为缺口，不虚构。
- **讲得清**：区分三态——「图中直接可读」（字面值）、「合理推断」（由标定插值或趋势外推，标为 `inferred`）、「无法确定」（未显示）。趋势与统计结论必须给出图面证据支撑。
- **交得出**：输出带单位、精度、误差范围的结构化数据；保留读取路径——标定锚点、残差、换算公式、所用 locator+quote，便于复核与复现。
- 无坐标刻度、图被裁剪、图例缺失、单位不明、图像过曝、曲线重叠时：分别标 `no_ticks`/`cropped`/`missing_legend`/`unknown_unit`/`overexposed`/`overlapping`，能读多少算多少，读不出的列入 `pending_human`。

## 6. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用性）。
- [ ] 坐标轴类型、刻度起点/终点/间隔、单位量级读对；log 轴未当线性轴、mV 未当 V（读得准）。
- [ ] 曲线/数据点/误差线/峰位峰强/显著性标记/比例尺/子图编号/图例系列还原完整，非数据元素未混入（提得全）。
- [ ] 趋势与统计结论区分直接可读/合理推断/无法确定，且有图面证据（讲得清）。
- [ ] 数值带单位、精度与误差范围；标定锚点与残差可复核（交得出）。
- [ ] 每个数值/结论有 locator + 逐字 quote；冲突来源都记录为 source_conflict（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件/缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺参数、超大文件四种情况均优雅降级为合法结果（异常处理）。
- [ ] 交付前 `main.py --help`、`axis_calibration.py --help`、`selftest.py`、`verify` 各跑一遍退出码 0（运行稳定性）。

## 7. 降级策略

- 空输入/无材料：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造坐标轴、数值与章节。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 缺 case.json（但存在材料）：`status=input_error`，仍写合法骨架并回填缺省字段 `answer`。
- 图像型表格、过曝/裁剪图、无文字层扫描件、乱码字体：分别标 `limitations`（`image_table`/`overexposed`/`cropped`/`scanned`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用可读部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations + errors），不让进程崩溃；骨架已在阶段 0 落盘，异常只做增量标注。

## 8. 最小调用示例（示意，非正式案例结果）

```bash
python3 -B scripts/main.py bootstrap   # 落骨架
python3 -B scripts/axis_calibration.py convert --input /app/work/anchor.json --output /app/work/points.json
python3 -B scripts/main.py verify      # 校验契约
python3 -B scripts/selftest.py         # 脚本自检
```

`anchor.json`（示意输入）：`{"x_axis":{"scale":"linear","unit":"mM","anchors":[{"pixel":100,"value":0},{"pixel":500,"value":100}]},"y_axes":{"left":{"scale":"linear","unit":"mV","anchors":[{"pixel":400,"value":0},{"pixel":0,"value":10}]}},"points":[{"pixel_x":300,"pixel_y":200,"label":"p1"}]}`；`points.json`（示意输出）含 `data_x/data_y/x_unit/y_unit` 与标定残差。该示例只说明接口，不冒充正式案例结果。
