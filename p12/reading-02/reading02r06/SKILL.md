---
name: sci-figure-parsing
description: 科研图表结构化解析与可复核 Skill：坐标轴类型（线性/对数/双轴）与刻度/单位判定、像素↔数据坐标标定、曲线与数据点/误差线/显著性标记/比例尺提取、多子图与图注关联、逐元素证据溯源（locator+quote）与诚实降级。当需要把科研图片/PDF 中的图表读成带单位、精度与误差范围的结构化数据，并保留可回到原图的读取路径时使用。
version: 2.0.0
---

# sci-figure-parsing：科研图表结构化解析

## 1. 角色与何时使用
把一张或一组科研图表（折线/散点/动力学曲线、光谱、柱状/箱线、显微图像、多子图）解析为**可复核的结构化数据**，而非一段总结文字。目标四项：读得准（轴类型、刻度起点与间隔、单位量级）、提得全（曲线、数据点、误差线、峰位峰强、显著性标记、比例尺、子图编号）、讲得清（区分“图中直接可读 / 合理推断 / 无法确定”）、交得出（带单位、精度、误差范围 + 可复核读取路径）。
不适用：不需要回到原图证据的泛化问答；仅凭图像下“物质成分/诊断”等越界科学结论（本题只读图，不做越界推断）。

## 2. 输入契约
- 运行时输入固定为 `/input/case.json`（含 case_id 与 output_contract）与 `/input/task.md`；科研材料（原图、PDF、表格、文本）也在 `/input/` 下，可能在子目录。
- 先递归扫描 `/input` 发现文件，不假设固定文件名/键名：PDF 按 `%PDF-` 魔数，图片按 PNG/JPEG/GIF/TIFF/WEBP 魔数，Office 按 `PK\x03\x04`，其余按文本探测。
- 修订 v2 事实：每例必做对象 = **1 张给出的原图 + 全部原表**；题面/图注提到但**未给像素**的图表只能列入缺口（not_reported），不得构造。
- 工作目录 `/app/work`（临时），最终产物写 `/app/output/`（含 result.json）。
- case.json 可能缺 output_contract：缺省契约字段为 `answer`；未知键不删除、不改名。

## 3. 输出契约（`/app/output/result.json` 为硬性必需）
顶层至少含：`case_id`（字符串）、`status`（`ok|partial|insufficient_evidence|input_error` 之一，诚实标注）、case.json `output_contract` 的**全部字段**（原样键名；缺值给 `null`/`[]`）、`artifacts`（主产物名→相对路径）、`sources`（数组，每项 `locator`+`quote`，可加 `page`/`type`/`confidence`）、`uncertainty`（`not_reported`/`conflicts`/`low_confidence` 三数组）、`pending_human`（需人工接管项）、`errors`/`degradations`/`limitations`、`change_log`（每次落盘记一条）。
除 result.json 外必产出的**中间表示**（本 Skill 核心设计）：`plan.json`、`figure_model.json`、`manifest.json`；可选 `report.md`、`full_text.md`、`*.csv`（数字化数据点）、`calib_result.json`。result.json 的 artifacts 用相对路径指向实际存在的产物。

## 4. 中间表示（可复核的关键）
- `manifest.json`：输入文件清单（相对路径、kind、size、sha256），单文件 >2MB 跳过并记录。
- `plan.json`：契约字段逐条计划 + 图表解析任务清单 + `required_objects`（1 图 + 全部表）+ `mentioned_but_absent` 缺口。
- `figure_model.json`：按 `references/figure-model.md` 的 schema 记录图级/面板级/轴/系列/注释模型；每个元素带 locator+quote 与 confidence；轴标定由 `scripts/calibrate.py` 计算后回填。
- 原则：先落 `plan.json` 骨架，逐元素填 `figure_model.json`，最后按契约把结论回填 result.json——每一步都可复核、可增量改进。

## 5. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 partial 结果骨架，之后只做增量改进；任何异常都不许留空产物。**

| 阶段 | 时间窗 | 请求 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部 | `python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work` → result.json 骨架 + manifest.json + plan.json |
| 1 读图与标定 | 3–12 min | ≤24 | 原图/PDF + 骨架 | 渲染 PDF 页(若需)、逐面板读轴/刻度/图例/系列、OCR 文字、跑 `scripts/calibrate.py` 标定像素↔数据、figure_model.json 初稿 |
| 2 填字段与证据 | 12–14.5 min | ≤34 | 初稿 + task.md | 逐字段填 output_contract，每条结论回填 locator+quote，写 report.md / CSV / full_text.md |
| 3 定稿 | 14.5–15 min | — | result.json | `python3 -B scripts/selftest.py --input /input --output /app/output --work /app/work`；有问题修复后重跑，最后落盘 |

- 阶段 0：读 case.json/task.md，识别原图与表格；坏 JSON / 缺 case.json 自动降级为 `input_error`，空材料降级 `insufficient_evidence`，仍写合法骨架。
- 阶段 1：原图直接视觉读；PDF 内图表先用 `pdf-render-tool` 渲染为 PNG 再读；无文字层/模糊处用 `ocr-tool`，结果标 `type=ocr`。轴标定用 `scripts/calibrate.py`（线性/对数/双轴，输出残差）。每个像素读数记 `.px:<x>,<y>`。
- 阶段 2：按契约逐字段填值；未报告写 `not_reported`，冲突两项都记并标 `source_conflict`，低置信写 `low_confidence`，三者同步写进对应 uncertainty 数组。
- 阶段 3：`selftest.py` 校验结构 + 证据完整性 + 降级场景；非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行确定性一致（固定文件排序、稳定 JSON 键序、无随机成分；时间戳可用 `--now` 注入便于复现）。

## 6. 证据溯源与定位约定
- 每个关键结论/数值/图元必须能回到原图的**逐字片段**：文本类 quote 用 OCR/图注逐字原文；像素几何类 quote 用“视觉读数 + 精确像素锚点”字符串（如 `peak at px(412,388), y≈0.62`）。
- locator 约定：`fig<N>` / `.panel<label>` / `.axis:x|y1|y2` / `.tick:<label>` / `.series:<name>` / `.point:<i>` / `.peak:<i>` / `.errorbar:<i>` / `.sig:<i>` / `.scalebar` / `.caption` / `.px:<x>,<y>`。
- 冲突不隐藏：同指标两处不一致 → 都记录并标 `source_conflict`；无法确定 → `not_reported` 或 `pending_human`，不写成事实。

## 7. 自检清单（逐条可勾选，对应评分维度）
- [ ] result.json 合法 JSON；含 case_id、status、全部 output_contract 字段、artifacts、sources、uncertainty、pending_human、change_log（调用与易用 / 完整性）。
- [ ] 轴类型（线性/对数/双轴）、刻度起点与间隔、单位量级读对，不把 mV 当 V、不把对数当线性（读得准）。
- [ ] 曲线、数据点、误差线、峰位峰强、显著性标记、比例尺、子图编号、图注全部覆盖，非数据元素不入数据（提得全）。
- [ ] 趋势与统计结论有图内证据；明确区分“直接可读/合理推断/无法确定”（讲得清）。
- [ ] 数值带单位、精度、误差范围；数字化点有 CSV 与标定残差（交得出）。
- [ ] 每个数值/结论有 locator+quote；冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未给像素的图表列入 not_reported，不构造；缺软件/缺数据写 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺 case.json 三种降级为合法结果（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`calibrate.py --help`、`selftest.py --help` 与 `selftest.py --full` 各跑一遍退出码 0（运行稳定性）。

## 8. 降级策略
- 缺原图/材料不足 → `status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不编造轴/曲线/数值。
- 坏 JSON / 坏编码 → 捕获记 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 无坐标刻度/图被裁剪/图例缺失/单位不明/图像过曝/曲线重叠 → 分别标 `limitations`（`no_ticks`/`cropped`/`no_legend`/`unit_unknown`/`overexposed`/`overlap`）+ 人工接管位置，不猜测补齐。
- 缺软件（OCR 不可用/无法渲染）→ 标 `missing_software`，用可读部分降级 partial。
- 写盘失败 → 降级最小合法产物（至少 case_id + status + limitations），进程不崩。

## 9. 脚本（仅标准库，相对路径调用）
- `scripts/bootstrap.py`：输入发现 + result.json 骨架 + manifest.json + plan.json。
- `scripts/calibrate.py`：像素↔数据坐标标定（线性/对数/双轴）+ 残差 + 数字化点转换。
- `scripts/selftest.py`：result.json 结构/证据校验 + 三降级场景自检。
先 `--help` 看用法；运行顺序见阶段表。若相对路径不可用，先定位本 SKILL.md 所在目录（skill 根）再执行 `python3 -B <根>/scripts/bootstrap.py`。契约与 schema 细节见 `references/`；最小调用示例见 `references/example.md`（合成示例，非正式案例）。
