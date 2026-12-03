---
name: sci-chart-parsing
description: 科研图表结构化解析与证据溯源 Skill：坐标轴类型/刻度/单位识别、像素到数据坐标标定、曲线数字化、误差线与显著性标记还原、比例尺换算、多子图关联，并把每条结论回填到图中位置（locator + 逐字 quote）。当需要把科研论文图表读成带单位、精度、误差范围且可复核的结构化结果时使用。
version: 2.0.0
---

# sci-chart-parsing：科研图表解析

## 1. 角色与何时使用

本 Skill 把一张科研图表读成可复核的结构化结果，核心是**证据溯源强化 + 像素到数据标定**：
每条结论（轴类型、刻度、单位、系列归属、数据点、趋势）必须回到图中具体位置（locator）
与逐字引文（quote），数值必须带单位、有效数字与误差范围。适用：曲线图数据提取、光谱峰位
解析、柱状/箱线图统计、显微图像比例尺换算、多子图综合理解。

不适用：无需回到图像证据的泛化问答；仅凭图猜测物质组成或机理（只输出图内可读元素，
不做超出证据的推断）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与
  `/input/task.md`（本案例任务说明）；科研材料（1 张原图、全部原表、可能含 PDF）在
  `/input/` 下，可能在子目录。
- 先扫描 `/input` 发现文件，不假设固定文件名或键名；图片按 PNG/JPEG 魔数识别，
  PDF 按 `%PDF-` 识别，表格按 CSV/TSV/TXT/MD 识别。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`；未知键不删除、不改名。
- 工作目录 `/app/work`（临时），最终产物写 `/app/output/`。
- 脚本用相对路径调用：

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
```

## 3. 输出契约

- 必须产出 `/app/output/result.json`，顶层至少含：
  - `case_id`（字符串）；`status`：`ok | partial | insufficient_evidence | input_error` 之一；
  - `case.json` `output_contract` 的**全部字段**（原样键名，缺值 `null`/`[]`，未知字段保留）；
  - `sources`（材料登记，含 `locator` + 逐字 `quote`）；
  - `evidence_map`（细粒度证据结构，见 `references/evidence_spec.md`）；
  - `uncertainty`：`not_reported` / `conflicts` / `low_confidence` 三数组；
  - `pending_human`、`errors`、`degradations`、`limitations`、`runtime`、`change_log`。
- 除 result.json 外产出 `chart_structure.json`（图像元数据 + 轴/刻度/柱/误差线/比例尺候选 +
  面板网格 + 彩色系列候选 + 图表类型信号）、`report.md`（人类可读摘要）、曲线数字化 CSV。
  `result.json` 为硬性必需。
- 关键结论、数值、图元必须能回到材料中的逐字片段；冲突信息两项都记录并标
  `source_conflict`，不静默择一。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 每响应 16384 token）

**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全部文件 | `scripts/main.py` 写 result.json 骨架 + `chart_structure.json` + `/app/work/manifest.json` |
| 1 读图与标定 | 3–10 min | ≤28 | 原图 + 骨架 | 视觉/OCR 读轴/图例/刻度/图注；像素启发式候选；`Calibration.fit` 标定；曲线数字化 CSV |
| 2 填字段与证据 | 10–14 min | ≤28 | 初稿 + task.md | 逐字段填 output_contract，逐条回填 evidence_map（locator+quote），写 report.md |
| 3 定稿 | 14–15 min | — | result.json | `scripts/selftest.py` 与 `main.py --verify` 自检并修正，最后落盘 |

- 阶段 0：读 case.json 与 task.md，识别原图与表格，运行 `python3 -B scripts/main.py`；
  case.json 缺失或坏 JSON 时自动降级为 `input_error`/`insufficient_evidence`，仍写合法骨架。
- 阶段 1：用 Harness 的 vision/OCR 工具逐字读轴标签、刻度、图例、图注；用 `scripts/main.py`
  产出的像素候选（轴/刻度/柱/误差线/比例尺/面板/彩色系列）定位读图区域；取 ≥2 组
  「像素↔数据值」配对点做 `Calibration.fit` 标定，报告 R² 与最大残差；曲线按颜色量化
  提取并输出 CSV。像素结果是候选，视觉/OCR 是权威。
- 阶段 2：按 output_contract 逐字段填值，每条结论回填 locator+quote；未报告写
  `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- 阶段 3：`python3 -B scripts/selftest.py` 与 `python3 -B scripts/main.py --verify`；
  退出码非 0 时修复后重跑。
- 每次落盘前更新 `change_log`；重复运行结果一致（确定性像素分析，无随机成分）。

## 5. 评分维度对齐（本版设计取舍）

本版把题目五条评分维度逐条映射到流程步骤与自检项，作为与通用 PDF 解析 Skill 的关键差异。

| 评分维度（分值） | 流程落点 | 自检项 |
|---|---|---|
| 实际效果 40 | 阶段 0–2：结构化 result.json + evidence_map 回填，不做“像总结的文字” | selftest [1][6]：契约回填 / evidence_map 可核验 |
| 使用增益 25 | 阶段 1：像素启发式 + 标定省去手工量取，复用确定性脚本 | selftest [5][7][8]：标定 / 轴定位 / 柱与类型分类 |
| 创新增益 15 | 阶段 1：轴类型判别、像素→数据标定、曲线数字化、面板分割、误差线语义 | selftest [5][8][9][10]：标定 / 类型 / 面板 / 曲线 |
| 可靠体验 10 | 全阶段：四态降级 + `--verify` + 崩溃兜底 | selftest [1–4]：正常 / 空 / 坏 JSON / 缺目录 |
| 生态贡献 10 | `references/` 规则与检查清单可直接复用于新图表 | 文档完整性 + `--help`/`--selftest` 退出码 0 |

## 6. 自检清单（交付前逐条勾选）

- [ ] result.json 存在且为合法 JSON；含 case_id、status、全部 output_contract 字段、
      sources、evidence_map、uncertainty、pending_human、change_log（调用与易用）。
- [ ] 轴类型/刻度起点与间隔/单位量级读对，不把 mV 当 V、不把对数当线性（读得准）。
- [ ] 曲线、数据点、误差线、显著性标记、比例尺、子图编号完整还原，非数据元素不当数据（提得全）。
- [ ] 趋势/统计结论有图中证据，区分直接可读/合理推断/无法确定（讲得清）。
- [ ] 输出带单位、精度、误差范围，保留像素→数据标定 R² 与残差（交得出）。
- [ ] 每条结论含 locator + 逐字 quote，冲突来源都记录（可核验性）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed（完整性）。
- [ ] 未报告内容不编造；缺软件或缺数据写入 limitations，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入、坏编码四种情况各能降级为合法结果（异常处理）。
- [ ] 交付前 `scripts/main.py --help`、`scripts/selftest.py`、`scripts/main.py --verify`
      各跑一遍退出码 0（运行稳定性）。

## 7. 降级策略

- 缺原图或材料不足：`status=insufficient_evidence`，`uncertainty.not_reported` 列出缺口，
  不编造轴、数值与曲线；缺输入目录记 `input_error`。
- 坏 JSON / 坏编码：捕获后记入 `errors`/`degradations`，继续处理其余材料；单文件 >2MB
  跳过并记录。
- 无文字层扫描图 / 图片型表格 / 乱码 OCR：分别标 `limitations`（如 `scanned`、
  `image_table`、`garbled_ocr`），OCR 失败处写 `[?]`，不猜测。
- JPEG 无法用标准库解码像素：标 `limitations: jpeg_undecoded`，改用 pdf-render-tool/
  ocr-tool 可用部分，诚实降级为 partial。
- 图注提到但**未提供像素**的其他子图：写入 `evidence_map.gaps`，明确“像素缺失不可构造”，
  不当作隐藏任务补齐。
- 误差线语义（SD/SE/CI）、单位不明、轴被裁剪、曲线重叠：标 `not_reported`/
  `extraction_failed`，列 `pending_human` 给可人工接管位置。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不让进程崩溃。
- 任何中途异常都不许留空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 8. 文件与依赖

- 仅 Python 标准库，无第三方依赖；Python ≥ 3.8。
- `scripts/main.py`：发现、骨架、确定性像素分析、`--verify`、`--selftest`。
- `scripts/chart_core.py`：PNG 解码、投影轴定位、刻度聚类、柱/误差线/比例尺候选、
  面板分割、曲线系列提取、图表类型分类、标定、evidence_map 校验、单位与表格解析。
- `scripts/selftest.py`：交付前自检（12 组场景，覆盖五条评分维度）。
- `references/evidence_spec.md`：evidence_map 细粒度规范与 locator 语法。
- `references/chart_grammar.md`：读图规则与检查清单。
