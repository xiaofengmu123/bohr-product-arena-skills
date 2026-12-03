---
name: sci-chart-reading
description: 科研图表解析 Skill：把一张或一组科研图表读成可复核的结构化结果，重点识别坐标轴类型（线性/对数/双轴）、刻度起点与间隔、单位量级、图例与系列对应、数据点、误差线、显著性标记、峰位峰强、比例尺与子图编号，做像素到数据坐标的标定，输出带单位、精度与误差范围的结构化数据并逐项回到原图证据。当需要解析曲线图、散点图、柱状图、箱线图、光谱图、显微图或多子图并交付可核验结果时使用。
version: 1.0.0
---

# sci-chart-reading：科研图表解析与可复核读取

## 1. 角色与何时使用

本 Skill 把科研图表读成“可用、可复核”的结构化结果，而非一段像总结的文字。覆盖四件事：**读得准**（轴类型、刻度、单位量级，不把 mV 当 V、不把对数轴当线性轴）、**提得全**（曲线、数据点、误差线、峰位峰强、显著性标记、比例尺、子图编号，不把非数据元素当数据）、**讲得清**（结论区分“图中直接可读 / 合理推断 / 无法确定”）、**交得出**（带单位、精度、误差范围的结构化数据 + 可复核读取路径）。

适用：曲线/散点/柱状/箱线/光谱/显微图/多子图解析、坐标轴与单位识别、图例与系列匹配、图表科学信息解释、核验与知识结构化。
不适用：无需回到原图证据的泛化问答；需要理解公式或显微图科学含义的推理（本题只按图表结构元素识别并标定，不要求理解深层含义）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`；科研材料（原图片、原表、PDF）也在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名：图片按 PNG/JPEG 魔数、PDF 按 `%PDF-` 识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本一律用相对路径调用：`python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work`。
- 每例必做对象：给出的 1 张原图片及全部原表；图注提到但未给像素的其他图明确列缺口，不构造。

## 3. 输出契约

- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`（字符串）；
  - `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`，未知字段保留）；
  - `chart` / `tables` / `conclusions`：结构化主结果；
  - `sources`：数组，每项含 `locator`（页码/区块/图元/表单元格，如 `fig1.y_axis`、`tab1.r3c2`）与 `quote`（逐字原文），可加 `page`/`type`；
  - `uncertainty`：对象，含 `not_reported` / `conflicts` / `low_confidence` / `gaps` 四个数组；
  - `pending_human`：需人工复核的事项；
  - `change_log`：按 `step` 序号与内容 `digest` 记录每次落盘（不记墙钟时间，保证确定性）；
  - `errors` / `degradations` / `limitations` / `runtime`。
- 除 result.json 外可产出 `report.md`（人类可读摘要）、`structure.json`（轴/系列/表格结构）、`series.csv`（标定后数据点）等可编辑产物；`result.json` 为硬性必需。
- 关键数值、轴类型、单位、图元必须能回到材料的逐字片段；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `scripts/main.py bootstrap` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 读图与标定 | 3–12 min | ≤24 | 原图片 + task.md | 逐轴刻度 `{value,pixel}`、`scripts/calibration.py` 标定、`analysis.json` 初稿、`evidence.json` |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 output_contract、填 chart/tables/conclusions、回填 locator+quote、`report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | `scripts/main.py verify` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别图片/表格，运行 bootstrap；case.json 缺失或坏 JSON 时脚本自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架。
- 阶段 1：优先直接读原图片（视觉），逐轴记刻度标签与像素位置；有 PDF 文字层时用 pdf-text-tool 提取图注/表，扫描件用 pdf-render-tool + ocr-tool 并标 `source=ocr`。把刻度 `{value,pixel}` 写入 `/app/work/calib.json`，运行 `python3 -B scripts/calibration.py --spec /app/work/calib.json --out /app/work/calib_report.json [--csv /app/output/series.csv]`；r²<0.999 或最大相对误差 >5% 标该轴 `valid=false`，不用于正式读数。
- 阶段 2：按 output_contract 逐字段填值，每条结论回填 locator+quote；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`，无法确定写 `unknown`。把 chart/tables/conclusions 写入 `/app/work/analysis.json`，sources 写入 `/app/work/evidence.json`，再运行 `python3 -B scripts/main.py finalize --input /input --output /app/output --work /app/work` 合并落盘。
- 阶段 3：`python3 -B scripts/main.py verify --input /input --output /app/output --work /app/work`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果字节级一致（确定性，无随机成分、无墙钟时间）。

## 5. 自检清单（对照评分维度，逐条勾选；脚本在 scripts/selftest.py）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 坐标轴读得准：轴类型（线性/对数/双轴）、刻度起点与间隔、单位量级均逐字依据，未把 mV 当 V、未把对数轴当线性轴。
- [ ] 元素提得全：曲线、数据点、误差线、峰位峰强、显著性标记、比例尺、子图编号、图例系列对应完整，非数据元素未混入数据。
- [ ] 结论讲得清：趋势与统计结论有图中证据，逐项标 `read / inferred / unknown`，区分“直接可读/合理推断/无法确定”。
- [ ] 数据交得出：输出带单位、精度、误差范围的结构化数据，`series.csv` 可复现，读取路径可回到 locator。
- [ ] 每段数据、每张表可指回页码/图元/单元格，读不出的部分如实标注（核得回）。
- [ ] 每个数值或结论都有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 字段四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `scripts/main.py --help`、`calibration.py --help`、`selftest.py --help` 与 `selftest.py` 各跑一遍退出码 0（运行稳定性）。
- [ ] bootstrap 与 finalize 重复运行字节级一致（确定性，本版重点）。

## 6. 降级策略

- 缺输入目录/空输入：`input_error`/`insufficient_evidence`，写合法骨架，退出码 0，不抛异常。
- 坏 JSON / 坏编码：捕获记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 图被裁剪、无刻度、图例缺失、单位不明、图像过曝、曲线重叠：对应元素入 `uncertainty` 与 `limitations`，标 `not_reported`/`low_confidence`，不猜补。
- 图注提到但未给像素的图：列入 `elements.missing_elements`/`uncertainty.gaps`，明确为缺口，不构造、不当作隐藏任务补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，改用可用部分，诚实降级为 `partial`。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 确定性保证（本版侧重）

同一输入两次运行必须产出字节级一致的 result.json。实现：JSON 统一 `sort_keys=True, ensure_ascii=False, indent=2` 序列化；`change_log` 只记 `step` 序号与内容 `digest`，不记墙钟时间；文件发现按路径排序；标定用普通最小二乘，无随机初始化；三个脚本均无随机数、无 `datetime.now()`。交付前跑 `python3 -B scripts/selftest.py` 验证第 6 项“重复运行字节一致”。

## 8. 边界

- 不做“通用大而全”的读图系统：一次聚焦一类图表的一个真实难点（像素到数据坐标标定 + 证据溯源）。
- 没有真实材料时输出“材料不足”而非示例填充；正式案例结果不预写、不冒充。
- 脚本只依赖 Python 标准库；运行环境自带的 pdf/ocr/office 工具仅作为阶段 1 的辅助，缺失时如实降级。
