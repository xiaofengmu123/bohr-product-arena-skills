---
name: battery-plot-spec
description: 从电池测试材料（充放电电压/容量/循环/库仑效率数据表、CSV/TSV/TXT/DAT/XLSX/JSON，可含论文图注）构建「数据层 + 视图层」分离的中间表示，经渲染前 check 校验后生成可编辑 SVG，再导出 PNG/PDF 与合规 result.json。适用于电池充放电曲线、循环性能、倍率性能等科研作图；不用于电化学机理建模、统计推断或海报美化。核心差异化：plot_spec 按列名引用 dataset（不内嵌坐标），数据与视图解耦；渲染前 check 提前校验列绑定；纯标准库 XLSX 读取与 PNG 光栅化兜底。
version: 1.0.0
---

# 电池充放电与循环性能作图（battery-plot-spec）

## 1. 角色与何时使用

负责「电池测试材料 → 数据层/视图层中间表示 → 可编辑图稿 → 合规导出件」的完整链路。适用：
充放电曲线（电压 vs 容量/比容量，按循环与充放分支分组）、循环性能（容量 + 库仑效率 vs 循环
次数双轴）、倍率性能等科研数据图。判定成功不看美观，只看三点可检验标准：① 每个序列、数值、
单位都能指回材料的逐字片段（locator + quote）；② 图例/配色/坐标轴与所依据数据逐项一致，改数据
或改 spec 可确定性重绘；③ 交付物同时含可编辑源文件、结构化中间表示与 result.json。

不适用：电化学机理推断、统计建模、论文正文写作、海报艺术化排版。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`（评分必填字段）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件由 case.json 指定或放在 `/input/` 下，脚本自动发现
  （`*.csv/*.tsv/*.txt/*.dat/*.data/*.xlsx/*.json/*.md/*.pdf` 等）。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补电压/容量/循环/浓度/单位。** 工作目录
`/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 case.json 中 `output_contract` 声明的全部字段**，
并保证以下键存在：`case_id`、`status`、`primary_outputs`、`editable_source_files`、
`export_files`、`provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、
`errors`、`degradations`、`change_log`、`runtime`。`status` 取
`complete | partial | failed | insufficient_evidence | input_error`。

数据层/视图层 schema 见 `references/spec-schema.md`；契约与提交自检见
`references/contract-checklist.md`。数组为空时必须在 `uncertainty`/`errors` 说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) |
| 1 抽取建模 | 3–7 min | ≤20 | 材料 → dataset.json + plot_spec.json + plan.json |
| 2 校验成图 | 7–12 min | ≤20 | plot_spec → check → figure.svg → PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json |

具体步骤（脚本均从 Skill 根目录用相对路径调用，全部只用 Python 标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial/failed` 骨架。
2. **抽取建模**：`python scripts/main.py extract ...` 发现并解析材料为 `dataset.json`（数据层，
   忠实保留列名/单位/数值），按列角色识别构建 `plot_spec.json`（视图层，仅按列名引用数据 + 过滤器，
   不内嵌坐标）与 `plan.json`（决策记录），把 sources/evidence/provenance 增量回写 result.json。
3. **渲染前 check**：`python scripts/main.py check --spec ... --dataset ...` 校验列绑定/轴量纲/
   图例同源，**先于渲染失败即报错**（快速失败，避免产出错误图面）。
4. **生成源文件**：`python scripts/main.py render --spec ... --dataset ... --svg /app/output/figure.svg`。
   渲染器在运行时把列名解析为坐标（`plot_spec + dataset → SVG` 纯函数）。
5. **导出与自检**：`python scripts/main.py export ...`；再
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py merge ...`，逐条过 §5 清单，修复方向/图例/双轴不一致，
   补 limitations，置 status。

快捷方式：`python scripts/main.py run --input /input --out /app/output --work /app/work`
依次执行上述步骤并增量写盘；任一步异常都保留已写产物并记录到 errors/degradations。

## 5. 数据/视图分离与可复核（本版侧重点）

与「图元内嵌坐标」型中间产物不同，本包把数据与视图拆成两层：

- **`dataset.json`（数据层）**：忠实保留表头名、列角色、单位与列式数值数组，不混入绘图样式。
  数据可信、可独立做哈希/审计；改数据只动这一层。
- **`plot_spec.json`（视图层）**：只声明「画什么」——`column_x`/`column_y`（按列名引用）、
  `filters`（循环/充放分支/样品过滤）、轴绑定、样式与图例。**不内嵌坐标数组**，同一 spec 可复用于
  同 schema 的不同数据，改数据不必重建 spec。
- **渲染前 `check`**：在渲染前校验「引用的列是否存在、过滤列是否存在、双轴量纲是否混用、
  图例 series_id 是否有效」，把错误提前到画图之前，而不是画完再返工。
- **证据溯源**：`evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文），缺任一者
  validate 报错。`status` 五态：`confirmed / inferred / pending_human / conflict / not_reported`。
  渲染器把 `evidence_id`/`source_ref` 写入 SVG 的 `data-evidence-id`/`data-source-ref`。冲突不隐藏；
  不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料 → 数据/视图中间表示 → check → SVG → 导出」，不是套模板插画
- [ ] 每个序列的列绑定、充放方向、图例名与数据表列逐项一致（充放不颠倒、左右轴不串）
- [ ] 图中不出现材料中不存在的循环号/容量/电压/单位
- [ ] 图例项、配色、线型、刻度与数据表分类和数值逐项一致
- [ ] 覆盖面板、序列、图例、轴标签、单位、子图标题等必要图面元素
- [ ] evidence_map 每条含 locator + 逐字 quote，可独立复核

**使用增益（25）**
- [ ] 改数据后重跑 `extract → render` 即可重绘；同 schema 下改数据不必改 spec
- [ ] 输出可编辑 SVG，改标签/范围只改 spec 不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 数据/视图分离的抽取方法可说明（§5 + references/spec-schema.md）
- [ ] 图例与 series 同源（legend.items 由 series 派生，非二次维护）
- [ ] 渲染前 `check` 与渲染后 `validate` 真实运行（两道校验，顺序不同）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（固定调色板、确定性布局、无随机）
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 列角色识别/配色/图例/导出预设可复用；纯标准库 XLSX 读取可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 pdftotext/OCR 抽取，并在 sources 标注「OCR 识别，需人工复核」。
- 列未识别/材料缺失 → 写 `uncertainty`，不确定的序列不画，绝不编造循环号/浓度/单位。
- 外部渲染器（rsvg-convert / inkscape / cairosvg）不可用 → 用内置纯标准库光栅化兜底生成
  几何 PNG（无文本层），export_files 记 `status=ok(fallback)` + note；SVG 始终是带完整文本的
  权威可编辑源文件，不伪造「已嵌入字体」声明。
- 坏 JSON/坏编码/空输入 → 捕获并记录到 `errors`/`degradations`，继续处理其余材料；空输入退出码 0。
- 单文件超 5MB → 截断读取并记录，不崩溃；XLSX 无 zip 或无共享字符串表时如实标注解析失败。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不在 result.json 冒充完成；不伪造评测分数。

## 8. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py check --spec <plot_spec.json> --dataset <dataset.json>`
- `python scripts/main.py render --spec <plot_spec.json> --dataset <dataset.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python scripts/main.py merge --result ... --spec ... --work ...`
- `python scripts/main.py run --input /input --out /app/output --work /app/work`
- `python -B scripts/selftest.py`

实现拆分为 `scripts/main.py`（薄调度层，<30KB）与 `scripts/pipeline.py`（发现/解析/建模/check/
渲染/光栅化/导出/校验/合并）。
