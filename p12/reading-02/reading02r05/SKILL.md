---
name: sci-figure-reading
description: 科研图表解析 Skill：判别坐标轴类型（线性/对数/双轴）与单位量级，像素到数据坐标标定，曲线与数据点数字化，还原图例/系列/误差线/显著性标记/比例尺/子图编号，输出带单位、精度与误差范围的结构化结果并逐字溯源。用于科研图片与表格的解析、提取、问答与核验。
version: 1.0.0
---

# sci-figure-reading：科研图表解析

## 1 角色与何时使用
本 Skill 把一张科研原图及全部原表解析为可复核的结构化结果：坐标轴类型/刻度/单位、图例与系列、数据点与误差线、显著性标记、比例尺、子图编号、表格行列与单元格归属。适用于图表解析、曲线数字化、光谱/统计/显微图像特征提取、多子图综合与核验。
不适用：无需回到原图证据的泛化问答；要求仅凭图像推断物质组成或机理的越界结论。

## 2 输入契约
- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`（本案例任务说明）；科研材料也在 `/input/` 下，可能在子目录。
- 本赛道修订 v2：每例必做对象是给出的 **1 张原图片与全部原表**；未给像素的其他图注按「未提供」列缺口，不构造、不当作隐藏任务。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名：图片按 PNG/JPEG/GIF/TIFF/WebP 魔数识别，PDF 按 `%PDF-`，表格按 CSV/TSV/XLSX 识别。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- case.json 可能缺 output_contract 或为空：此时缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本一律相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3 输出契约（本版重点：字段逐一对齐 output_contract）
- 硬性必需 `/app/output/result.json`，顶层包含：
  - `case_id`：字符串；
  - `status`：`ok | partial | insufficient_evidence | input_error`；
  - case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
  - 信封字段 `sources` / `uncertainty` / `pending_human` / `change_log` / `errors` / `degradations` / `runtime` / `limitations`；
  - `contract`：output_contract 的原样快照，供逐键审计。
- 契约对齐规则：
  - 契约键逐字复制到顶层；契约值为非 null 的占位（如 `[]`/`{}`/`""`）原样保留，阶段 2 就地回填。
  - 信封保留键名：`case_id,status,sources,uncertainty,pending_human,change_log,errors,degradations,runtime,limitations,contract`。契约键与保留键同名时，契约原值保存在 `contract.<键>`，顶层由信封字段占用。
  - `sources` 每项含 `locator`（如 `fig1.left_axis.tick(3)` / `table1.r4.c2` / `p3.para2`）与 `quote`（逐字原文/轴标签/图例文字），可加 `page`/`type`/`series`。
  - `uncertainty` 含 `not_reported` / `conflicts` / `low_confidence` / `extraction_failed` 四个数组；冲突两项都记录并标 `source_conflict`，不静默择一。
  - 每个契约字段标注字段状态四态之一：`reported / not_reported / source_conflict / extraction_failed`。
  - `change_log` 按时间记录每次落盘与改动（ts/action/detail），**每次写盘前追加**。
  - 数值必须带单位、精度与误差范围；结论区分「图中直接可读 / 合理推断 / 无法确定」三级。
- 除 result.json 外可产出 `report.md`（人类可读摘要）、`full_text.md`、`structure.json`、`series_*.csv`（数字化曲线）等可编辑产物；result.json 为硬性必需。

## 4 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求上限 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `scripts/bootstrap.py` 写 result.json 骨架 + /app/work/manifest.json |
| 1 读图与标定 | 3–10 min | ≤26 | 原图 + 原表 + 骨架 | 坐标轴/单位/图例/系列/误差线/显著性/比例尺/子图判别；`scripts/calibrate.py` 标定；structure.json 初稿 |
| 2 填字段与证据 | 10–14 min | ≤32 | 初稿 + task.md | 逐字段回填契约；evidence map；report.md |
| 3 定稿 | 14–15 min | — | result.json | `scripts/selftest.py --verify-contract` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别原图与表格，运行 bootstrap.py；case.json 缺失/坏 JSON 自动降级为 `insufficient_evidence`/`input_error`，仍写合法骨架。
- 阶段 1：若模型可视图或平台提供图像读取，直接读图并记录像素坐标；否则用 pdf-render-tool 栅格化、ocr-tool 提取文字层，无像素通道时如实标 `no_pixel_access`。读图顺序：先轴（类型/刻度起点与间隔/单位量级，不把 mV 当 V、不把对数轴当线性轴），再系列与图例，再数据点/误差线/显著性标记，最后比例尺与子图编号。用 calibrate.py 做像素↔数据坐标标定与曲线数字化（线性/对数分别标定；双轴左右轴独立标定，各自系列各自标定）。
- 阶段 2：按 output_contract 逐字段填值，每条结论回填 locator+quote；未报告写 `not_reported`，冲突写 `source_conflict`，读不出写 `extraction_failed`，低置信写 `low_confidence`。表格按行列还原单元格归属；多子图不跨图错配编号。
- 阶段 3：`python3 -B scripts/selftest.py --verify-contract --case /input/case.json --result /app/output/result.json`；退出码非 0 时修复后重跑。
- 每次落盘前更新 change_log；重复运行科学结果一致（确定性标定，无随机成分）。

## 5 自检清单（对照评分维度，逐条勾选）
- [ ] result.json 存在且合法 JSON；含 case_id、status、全部契约字段、sources、uncertainty、pending_human、change_log、contract 快照（调用与易用性）。
- [ ] 坐标轴类型、刻度起点与间隔、单位量级已判别；mV 不读成 V、对数轴不读成线性轴（读得准）。
- [ ] 曲线、数据点、误差线、峰位峰强、显著性标记、比例尺、子图编号完整还原，非数据元素未混入（提得全）。
- [ ] 每个数值带单位、精度与误差范围；趋势与统计结论标注「直接可读/推断/无法确定」（讲得清）。
- [ ] 每条数值与结论有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 表格行列与单元格归属还原；多子图与图注/正文正确关联，不跨图错配（完整性）。
- [ ] 字段四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺像素通道写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`calibrate.py selfcheck`、`selftest.py` 各跑一遍退出码 0（运行稳定性）。

## 6 降级策略
- 缺原图或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造数值与图元。
- 坏 JSON 或坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；文本/表格 >2MB、图片 >25MB、PDF >50MB 跳过并记录。
- 无坐标刻度、图被裁剪、图例缺失、单位不明、图像过曝、曲线重叠、无像素通道：分别标 `limitations`（如 `no_scale`、`crop`、`legend_missing`、`unit_unknown`、`overexposure`、`curve_overlap`、`no_pixel_access`）与人工接管位置，不猜测补齐。
- 扫描件、图片型表格、乱码字体：标 `scanned` / `image_table` / `garbled_font`；加密 PDF 标 `encrypted`。
- 缺软件（如 OCR/渲染不可用）：标 `missing_software`，改用可用部分，诚实降级为 partial。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留下空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 7 脚本与资源
- `scripts/bootstrap.py`：输入发现、契约解析、result.json 骨架与 manifest 落盘（阶段 0）。
- `scripts/calibrate.py`：像素↔数据坐标标定（线性/对数）、曲线数字化与 CSV 导出、`selfcheck` 数值自检（阶段 1–2）。
- `scripts/selftest.py`：交付前自检（空输入/坏 JSON/缺输入/契约回环/键冲突五场景）与运行时 `--verify-contract` 契约校验（阶段 3）。
- `references/field_schema.md`：字段定义、locator 约定、不确定性分类与证据强度动词。
- `references/checklist.md`：逐条可勾选检查清单、降级矩阵与最小调用示例（标注为示例）。
