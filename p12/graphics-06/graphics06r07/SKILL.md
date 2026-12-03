---
name: battery-cycle-plot
description: 从电池测试材料（充放电电压/容量/循环/库仑效率数据表，可含 CSV/TSV/xlsx）抽取数值列与证据，构建可复核的结构化中间表示（plan.json + figure_model.json），由内置标准库渲染器生成可编辑 SVG，并导出 PNG/PDF 与 result.json。适用于电池充放电曲线、循环性能、倍率性能等科研作图；不用于电化学机理建模、统计推断或海报美化。本版核心强化点是「鲁棒性」：空输入、坏 JSON、坏编码、缺参数、超大文件、外部渲染器缺失都优雅降级、如实标注，绝不崩溃或伪造产物；每条序列/数值带 evidence_id 与逐字 quote。
version: 4.0.0
---

# 电池充放电与循环性能作图（battery-cycle-plot）

## 1. 角色与何时使用

负责「电池测试材料 → 结构化中间表示 → 可编辑图稿 → 合规导出件」的完整链路。适用：
充放电曲线（电压 vs 比容量，自动按容量拐点拆分 charge/discharge 段）、循环性能（容量 +
库仑效率 vs 循环次数双轴）、倍率性能等科研数据图。判定成功不看美观，只看四点可检验标准：
① 图中每个序列、数值、单位都能追溯到材料逐字片段；② 图例/配色/坐标轴与所依据数据逐项
一致，改数据后可确定性重绘；③ 交付物同时含可编辑源文件、结构化中间表示与 result.json；
④ 任何异常输入都以受控方式结束，留下合法结果并如实标注降级。

不适用：电化学机理推断、统计建模、论文正文写作、海报艺术化排版。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`（评分要求的必填字段）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（`*.csv/*.tsv/*.txt/*.dat/*.xlsx/*.xls/*.ods/*.json` 等）由 case.json 指定或放在
  `/input/` 下，脚本自动发现；不假设固定文件名或键名。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补电压/容量/循环/浓度/单位。** 工作目录
`/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：回填题目 `output_contract` 的全部字段（缺值给
`null`/`[]`，不改名、不删未知键），并保证以下键存在：`case_id`、`status`、
`primary_outputs`、`editable_source_files`、`export_files`、`provenance`、
`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、
`change_log`、`runtime`。`status` 取
`complete | partial | failed | insufficient_evidence | input_error`。

字段语义见 `references/contract-checklist.md`；图形模型 schema 见
`references/figure-model.md`。各数组为空时必须在 `uncertainty` 或 `errors` 中说明原因，
不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + plan.json |
| 1 抽取建模 | 3–7 min | ≤20 | 材料 → figure_model.json + evidence_map.json + sources/uncertainty |
| 2 成图导出 | 7–12 min | ≤20 | figure_model.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial/failed` 骨架。
2. **抽取建模**：`python scripts/main.py extract ...` 发现材料、解析表格、识别电压/容量/循环/
   库仑效率列、按容量拐点拆分 charge/discharge 段，写 `/app/work/plan.json`、
   `/app/work/figure_model.json`、`/app/work/evidence_map.json`（每条带 locator + 逐字 quote）。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_model.json --svg /app/output/figure.svg`。
   渲染器是 `figure_model -> SVG` 的纯函数。
4. **导出与自检**：`python scripts/main.py export --svg ...`；再
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge ...`，逐条过 §5 清单，补 limitations，置 status。

也可用 `python scripts/main.py run ...` 一键串行执行上述流程（每步检查点化，单步失败继续）。
交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 5. 鲁棒性规范（本版侧重点）

本包把「鲁棒性」前置为一级设计取舍。所有 I/O 边界都通过 `Result` 容器返回，绝不向调用方
抛异常；`main.py` 顶层兜底捕获异常并写 failed 结果。对照清单：

| 场景 | 要求 | 实现 |
|---|---|---|
| 空输入目录 | 退出码 0，写合法 partial 结果 | scaffold 无条件写骨架 |
| 坏 JSON / 坏编码 | 捕获并记录到 errors/degradations，继续处理其余材料 | load_json/read_text 容错 |
| 缺参数 / 未知参数 | 缺省指向 /input、/app/output、/app/work；缺必要参数受控退出码 2 | TolerantParser |
| 超大文件 | 单文件超 5MB 跳过并记录；行数超 10 万截断 | discover/parse 上限 |
| 写盘失败 | 原子写盘（temp + replace），失败降级到直接写 | atomic_write_text |
| 重复运行 | 同输入两次运行结果一致（确定性布局、无随机） | 纯函数渲染 |
| 外部渲染器缺失 | 保留 SVG，export_files 记 failed+reason，status=partial，不伪造 | export 探测降级 |

**证据溯源硬约束**：`evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文），
缺任一者 validate 直接报错。`status` 五态：`confirmed / inferred / pending_human / conflict /
not_reported`。渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
`data-source-ref`。冲突不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料 → 中间表示 → 图稿 → 导出」，不是套模板插画
- [ ] 每个序列、轴方向、单位、图例与来源一致（充放电不放倒、左轴右轴不混用）
- [ ] 充放电曲线按容量拐点拆分 charge/discharge 段，不是单调混画
- [ ] 图中不出现材料中不存在的循环号/容量/电压/单位
- [ ] 图例项、配色、刻度与数据表分类和数值逐项一致
- [ ] 覆盖面板、序列、图例、轴标签、单位、子图标题等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 改数据后能重绘（改 figure_model 或重跑 extract → render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字/数据表 → 结构化中间表示的抽取方法可说明（§5）
- [ ] 图例与 series 同源（legend.items 由 series.label 派生）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 空输入/坏 JSON/缺参数/超大文件/缺渲染器均优雅降级不崩溃
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] figure_model schema/配色/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 pdftotext/OCR 抽取，并在 sources 标注「OCR 识别，需人工复核」。
- 列未识别/材料缺失 → 写 `uncertainty`，不确定的序列不画，绝不编造循环号/浓度/单位。
- 外部渲染器（rsvg-convert / inkscape / magick / cairosvg）不可用 → 保留 SVG，
  `export_files` 记 `status=failed` + reason，`status=partial`，不伪造 PNG/PDF。
- 坏 JSON/坏编码/空输入/超大文件 → 捕获并记录到 `errors`/`degradations`，继续处理其余材料；
  空输入退出码 0。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <figure_model.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python scripts/main.py merge --result ... --evidence ... --spec ... --work ...`
- `python scripts/main.py run --input /input --out /app/output --work /app/work`
- `python scripts/main.py probe`
- `python -B scripts/selftest.py`

实现拆分为 `scripts/main.py`（薄调度层，<30KB）与 `scripts/core.py`（发现/解析/建模/渲染/导出/校验）。
