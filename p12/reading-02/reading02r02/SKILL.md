---
name: sci-chart-reading
description: 科研图表与数据表解析 Skill：坐标轴类型/刻度/单位判别、像素到数据坐标标定、曲线与数据点提取、误差线与显著性标记还原、原表结构化、逐项证据溯源与诚实降级。当需要把科研原图（曲线/光谱/统计/显微图）与数据表解析成可复核的结构化结果时使用。
version: 1.1.0
---

# sci-chart-reading：科研图表与数据表解析

## 1. 角色与何时使用

本 Skill 把案例给定的一张科研原图与全部原表解析成可复核的结构化结果，覆盖五个方向：曲线图数据提取、光谱峰解析、统计图理解、显微图比例尺换算、多子图关联。核心输出不是“像总结的文字”，而是带坐标、单位、精度与证据定位的结构化数据。

适用：坐标轴类型与刻度判别、像素到数据坐标标定、曲线/数据点/误差线/显著性标记/比例尺/子图编号还原、原表行列与单元格提取、趋势与统计结论的证据支撑。

不适用：无需回到图/表证据的泛化问答；对公式或图像科学含义的过度推理（本题只要求可验证的读数与“直接可读/合理推断/无法确定”三级判断，不要求理解机理）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`；科研材料（原图片、PDF、原表文件）在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名：PDF 按 `%PDF-`、PNG 按 `\x89PNG`、JPEG 按 `\xff\xd8\xff` 魔数识别；文本/JSON 按 `utf-8-sig` 解码判定。
- 每例必做对象 = **1 张原图片 + 全部原表**。task.md 指明主图与原表；未给像素的其他图注只登记为缺口，不构造、不臆造、不当作隐藏任务补齐。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- case.json 可能缺 output_contract：此时缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本一律用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层字段：

- `case_id`：字符串；
- `status`：`ok | partial | insufficient_evidence | input_error`，诚实标注；
- 回填 case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；缺契约时给 `answer`；
- `figures`：数组，每项至少含 `id/type/axes/series/data/evidence`；
- `tables`：数组，每项至少含 `id/columns/rows/cells/evidence`；
- `sources`：数组，每项含 `locator`（图/表内定位，见 `references/locator-spec.md`）与 `quote`（逐字 OCR 文本或读数依据）；
- `uncertainty`：`{not_reported:[], conflicts:[], low_confidence:[]}`；
- `pending_human`：需人工接管项；`change_log`：每次落盘与改动；
- `errors` / `degradations` / `limitations` / `runtime`（建议保留）。

除 result.json 外可产出 `report.md`、`figures.json`、`tables.json`、`datapoints.csv` 等可编辑产物；`result.json` 为硬性必需。

图表证据溯源：图元素 `quote` = 逐字 OCR 文本（轴标签、图例、刻度数字、题注），无文字处用读数依据（如 `x ticks: 120px→0, 380px→100, linear`）；表元素 `quote` = 逐字单元格文本。冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架（status=partial），之后只做增量改进，绝不重写为空。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 早落盘 | 0–3 min | ≤6 | /input 全部文件 | `bootstrap.py` 写骨架 + `work/manifest.json` |
| 1 读图读表 | 3–12 min | ≤24 | 主图+原表+骨架 | 逐元素读数，填 axes/series/data/tables，写 `figures.json`/`tables.json` |
| 2 标定与复核 | 12–14.5 min | ≤34 | 阶段1产物+task.md | `calibrate.py` 像素标定，逐字段填 output_contract、evidence、`report.md` |
| 3 定稿 | 14.5–15 min | — | result.json | `selftest.py --verify` 自检修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别主图与全部原表，运行 `bootstrap.py`；坏 JSON/缺输入自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：视觉逐子图读数（坐标轴类型、刻度、单位、图例、系列、数据点、误差线、峰、显著性标记、比例尺、子图编号）；原表用 pdf-text-tool/OCR/视觉读成行列与单元格，保留表注。无文字层或扫描件标 `source=ocr`。
- 阶段 2：对每个像素读点跑 `calibrate.py` 标定（线性/对数/双轴/比例尺），得到带单位、精度、误差范围的数据；每条结论回填 locator+quote；三级断言：图中直接可读 / 合理推断 / 无法确定。
- 阶段 3：`selftest.py --verify` 检查 schema 与 output_contract 完整性；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性，无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 合法 JSON，含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 必做对象无遗漏：1 张主图全部关键元素 + 全部原表；未给像素的图注已列缺口（提得全）。
- [ ] 坐标轴类型（线性/对数/双轴）、刻度起点与间隔、单位量级读对，不把 mV 当 V、不把对数轴当线性轴（读得准）。
- [ ] 曲线、数据点、误差线、峰位/峰强、显著性标记、比例尺、子图编号完整还原，非数据元素未混入（提得全）。
- [ ] 趋势与统计结论有图中证据，且区分“直接可读/合理推断/无法确定”（讲得清）。
- [ ] 数值带单位、精度、误差范围；每列数据可指回图/表定位与 quote（交得出）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入、超大文件各能降级为合法结果（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`calibrate.py --help`、`selftest.py --help` 与 `selftest.py --verify` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

- 缺主图或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造坐标、数值或结论。
- 坏 JSON/坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 无坐标刻度、图被裁剪、图例缺失、单位不明、图像过曝、曲线重叠：分别标 `limitations`（`no_ticks`/`cropped`/`missing_legend`/`missing_unit`/`overexposed`/`overlap`）与人工接管位置，不猜测补齐。
- 扫描件/无文字层/图片型表格/乱码字体：用 OCR/视觉，结果标 `source=ocr`；缺 OCR 时标 `missing_software` 并诚实降级 `partial`。
- 写盘失败：降级为最小合法产物（至少 case_id+status+limitations），不崩溃。
- 中途异常不留空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7. 图表专用方法

- 像素标定：`calibrate.py` 支持线性、对数、双轴、倒轴、比例尺五类标定，输出映射函数、刻度残差与换算后带误差的数值。
- 读数分级：`direct`（图中直接可读）→ `inferred`（合理推断，标注依据）→ `unknown`（无法确定，进 pending_human）。任何 inferred/unknown 都不写成事实。
- 原表：按行列/单元格归属输出，表注单列；合并单元格显式标注 colspan/rowspan；数值保留原文单位与精度。

## 8. 最小调用示例

```bash
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
# 阶段1：Agent 读图读表后，把坐标轴刻度像素读点写成 spec 并标定
python3 -B scripts/calibrate.py --spec /app/work/x_axis_spec.json --out /app/work/x_axis_calib.json
# 阶段3：定稿前自检
python3 -B scripts/selftest.py --verify --input /input/case.json --output /app/output/result.json
```

示意输出（标为示例，非正式案例结果）：

```json
{"case_id":"case-demo","status":"partial","answer":null,"figures":[],"tables":[],
 "sources":[],"uncertainty":{"not_reported":[],"conflicts":[],"low_confidence":[]},
 "pending_human":[],"change_log":[{"t":"...","action":"bootstrap","detail":"skeleton"}]}
```
