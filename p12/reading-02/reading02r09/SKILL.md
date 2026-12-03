---
name: sci-figure-reading
description: 科研图表解析 Skill：坐标轴与单位识别、像素→数据坐标标定、曲线/误差线/显著性标记/比例尺/多子图结构化提取，逐字证据溯源与诚实降级。用于把科研图片或原表解析为可复核的结构化数据。
version: 1.0.0
---

# sci-figure-reading：科研图表解析

## 1. 角色与何时使用

把一张或多张科研图表（折线/散点/柱状/箱线/光谱/显微图像/热图等）和原表解析为**可复核的结构化结果**：轴类型与单位、刻度、系列与图例对应、数据点、误差线、显著性标记、比例尺、子图编号与图注，并保留逐字证据。适用于本题的解析、数值提取、问答、核验与知识结构化。

不适用：无需回到原图证据的泛化问答；仅凭图像反推物质组成等超出“图中可读信息”的强推理（只做图表结构要素，不做含义强推断）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）和 `/input/task.md`（本案例任务）；科研材料（图片 PNG/JPEG、PDF、原表文本）同在 `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名/键名；图片按魔数 `\x89PNG`/`\xFFD8` 等识别，PDF 按 `%PDF-` 识别。
- 工作目录 `/app/work`；最终产物写 `/app/output/`。
- case.json 可能缺 `output_contract`：缺省契约字段为 `answer`；所有未知键不删除、不改名。
- 脚本一律用相对路径调用：`python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少包含：

- `case_id`：字符串；
- `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
- case.json `output_contract` 的**全部字段**（原样键名，缺值 `null`/`[]`，嵌套结构镜像保留，未知字段不删）；
- `sources`：数组，每项 `locator` + `quote`（逐字），可加 `page`/`type`/`confidence`；
- `uncertainty`：`not_reported` / `conflicts` / `low_confidence` 三个数组；
- `pending_human`：需人工接管的位置；
- `change_log`：按时间记录每次落盘与改动。

图表结果写入 `figure`（子图/轴/系列/数据点/误差线/显著性/比例尺/图注），原表写入 `tables`；关键数值必须带 `locator + quote + confidence`（`direct_read | inferred | undetermined`）。冲突项两项都记录并标 `source_conflict`。字段与证据规范见 `references/field-spec.md`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `bootstrap.py` 写 result.json 骨架 + `/app/work/manifest.json` |
| 1 标定与版式 | 3–10 min | ≤22 | 图片/PDF + 骨架 | 轴刻度像素锚点、`calibrate.py` 标定、`figure.json` 初稿 |
| 2 填字段与证据 | 10–14 min | ≤36 | 初稿 + task.md | 逐字段填 output_contract、evidence map、`report.md` |
| 3 定稿 | 14–15 min | — | result.json | `selftest.py` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别图片/PDF/原表，运行 `bootstrap.py`；缺 case.json 或坏 JSON 时自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：逐张图定位轴刻度像素坐标（用渲染工具坐标）与刻度数值，运行 `python3 -B scripts/calibrate.py` 拟合线性/对数映射并核对残差；标定写入 `figure.axes`，保留锚点与残差。
- 阶段 2：按 output_contract 逐字段填值；每条结论回填 locator+quote 并标三态；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- 阶段 3：`python3 -B scripts/selftest.py --output /app/output/result.json`；退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（无随机成分）。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 轴类型（线性/对数/双轴）、单位量级、刻度起点与间隔读对；不把 mV 当 V、不把对数轴当线性轴（读得准）。
- [ ] 曲线/系列、数据点、误差线、显著性标记、比例尺、子图编号、图注全部还原；不把非数据元素当数据（提得全）。
- [ ] 趋势与统计结论区分 direct_read / inferred / undetermined，且有图中证据支撑（讲得清）。
- [ ] 数据带单位、精度与误差范围，像素标定参数与残差可复核（交得出）。
- [ ] 每个数值/结论都有 locator + 逐字 quote；冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件/缺像素写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入各能降级为合法结果（异常处理）。
- [ ] 交付前 `python3 -B scripts/bootstrap.py --help`、`calibrate.py --help`、`selftest.py` 各跑一遍退出码 0（运行稳定性）。

## 6. 降级策略

- 无图/无表或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，不构造章节与数值。
- 坏 JSON/坏编码：捕获后记入 `errors`/`limitations`，继续处理其余材料；单文件超限跳过并记录。
- 无像素、无刻度、图被裁剪、图例缺失、单位不明、过曝或曲线重叠：分别标 `limitations`（`no_pixels`/`no_ticks`/`cropped`/`legend_missing`/`unit_unknown`/`overexposed`/`overlap`），置 `undetermined`，不猜测补齐。
- 缺软件（OCR/渲染不可用）：标 `missing_software`，用可用部分并诚实降级为 partial。
- 标定残差 >5%：该系列标 `low_confidence` 并附残差，不当精确值。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留空产物：骨架已在阶段 0 落盘，异常只做增量标注。
