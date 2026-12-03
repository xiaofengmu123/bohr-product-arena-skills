---
name: sci-bio-count-errorbars
description: 从生物实验数据表抽取样本量(n)、均值/计数与误差(SD/SEM/CI)，确定性计算统计量并渲染带误差线与样本量标注的分层可编辑 SVG，导出 PNG/PDF，完成证据溯源与 result.json 契约自检。强化方向：limitations/uncertainty 显式化，缺数据缺软件如实标注、不编造。
version: 1.0.0
---

# 生物实验样本计数与误差线（sci-bio-count-errorbars）

## 1. 角色与何时使用

负责「材料数据表 → 统计量 → 柱状图+误差线 → 可编辑 SVG + 导出件 → result.json」的完整链路。适用：生物实验的样本计数（n）、均值/计数柱状图、SD/SEM/95%CI 误差线、重复测量统计汇总。不适用：统计方法选择与假设检验设计、非柱状图的复杂机制图、论文正文写作。

判定成功三条（非美观）：① 每个柱、数值、误差与 n 都能溯源到材料（locator + 逐字 quote）；② 误差棒类型（SD/SEM/CI）与数值、单位逐项一致，改数据可重绘；③ 交付含可编辑 SVG 与 result.json，缺数据/缺软件时如实写入 limitations/uncertainty，绝不编造。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、`output_contract`、材料文件路径。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（CSV/TSV/JSON/PDF/图片）由 case.json 指定，或自动扫描 `/input/` 发现。**必须先读实际文件内容**，禁止仅凭文件名或领域标签脑补基因名、n、均值、误差、单位。PDF 优先 `pdftotext -layout` 抽文本层；无文本层则标记「需 OCR」。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 case.json `output_contract` 的全部字段**（缺值给 `null`/`[]`，不改名、不删未知键），并增补本包字段：

- `case_id`（缺失填 `unknown`）、`status`（`complete | partial | failed | insufficient_evidence`）
- `primary_outputs`、`editable_source_files`、`export_files`
- `provenance`（每个图元 ↔ `evidence_id` 互指）
- `evidence_map`：每条含 `id / claim_kind / claim / source_ref / locator / quote / status / basis / maps_to`；`locator`（结构化定位）与 `quote`（逐字原文）缺一，`validate` 报错
- `sources`、`uncertainty`、`limitations`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`

`status` 六态：`confirmed`（quote 支持）、`computed`（由原始值确定性计算 mean/SD/SEM/CI）、`inferred`（合理推断，notes 写推理）、`not_reported`（材料未记载，用于显式负向核验）、`conflict`（两来源不一致都记录）、`pending_human`（需人工）。各数组为空时在对应字段或 uncertainty/limitations 说明原因，不得静默省略。字段语义与图面语法见 `references/plot-grammar.md`，自检见 `references/checklist.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进**。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 材料 → evidence_map + figure_spec + sources/uncertainty/limitations |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec → figure.svg → PNG/PDF → 自检 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用，全部只用 Python 标准库）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也先写 `partial/failed` 骨架。
2. **抽取**：`python -B scripts/main.py extract ...`。解析摘要表（label/value/error/n）与原始重复测量（长/宽格式），计算 `n、mean、SD、SEM、双侧 95%CI`（纯标准库 t 分布），写 `/app/work/evidence_map.json`、`/app/work/figure_spec.json`、`/app/work/extraction_meta.json`。误差棒类型由表头判定（SD/SEM/CI），表头未注明则 `not_reported`，原始数据默认 SEM 但明确记入 uncertainty（可覆盖）。
3. **渲染**：`python -B scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。分层 SVG：layer-grid / layer-axes / layer-bars / layer-errorbars / layer-annotations / layer-xlabels / layer-legend / layer-title；柱与误差线带 `data-evidence-id`。
4. **导出与自检**：`python -B scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python -B scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json`。逐条过 §5 清单，修复实体/方向/图例不一致，补 limitations，置 status。

一条命令走完整管线：`python -B scripts/main.py autorun --input /input --out /app/output --work /app/work`。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→统计→成图→导出」，非套模板插画
- [ ] 每个柱/误差线/n 与来源一致；抑制≠激活、方向不倒置、包含≠并列（本题主要核验柱高、误差大小、n）
- [ ] 图中不出现材料中不存在的 n/均值/误差/单位/组名
- [ ] 图例、配色、误差棒类型与数据表逐项一致
- [ ] 覆盖柱、误差线、n 标注、轴刻度、单位、图例、标题等必要图面元素
- [ ] provenance/evidence_map 每条可定位到来源、可独立复核

**使用增益（25）**
- [ ] 改数据后能重绘（改 figure_spec.json 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 表格→统计量→误差线抽取方法可说明（§3 与 plot-grammar.md）
- [ ] 数据表驱动图例与误差棒语义（legend 与 error_bar 同源）
- [ ] 纯标准库 t 分布计算 95%CI，导出前 validate 真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 柱状图/误差线/配色/图例规范可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 降级策略（limitations/uncertainty 显式化，不编造）

- **缺误差棒语义**：表头只写 error/err 或原始数据未指定 SD/SEM/CI → 记 `not_reported`/`inferred` + uncertainty，图中标注「not stated / default SEM」，不冒充 SD 或 CI。
- **缺 n**：材料无样本量 → 不标注 `n=`，写 `not_reported` + uncertainty，绝不臆造 n。
- **缺 PDF 文本层** → pdftotext 失败则 sources/degradations 标注「OCR 需人工复核」。
- **缺数值列 / 空数据** → status=`insufficient_evidence`，limitations 写缺口，不生成空图冒充。
- **缺渲染器/字体** → 保留 SVG 源文件；export_files 记 `failed + reason`，degradations 写替代方案（rsvg-convert/inkscape/magick/cairosvg 任一）；无法嵌入字体则 font_check="none" 并写 uncertainty。
- **xlsx/图片** → 标准库不解析 xlsx，图片需 OCR：如实记 degradation，不伪造数值。
- **材料矛盾** → 两来源都记录并标 `conflict`，不确定实体标「推测」或画但注明。
- 所有 limitations 写入 `limitations` 与 `change_log`，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 7. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 探测调用）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python -B scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python -B scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python -B scripts/main.py merge --result <result.json> --evidence <ev.json> --spec <spec.json>`
- `python -B scripts/main.py autorun --input /input --out /app/output --work /app/work`
- `python -B scripts/selftest.py`（交付前自检，退出码 0）

实现：`scripts/main.py`（薄调度层）、`scripts/plot_core.py`（核心）、`scripts/selftest.py`（自检）。规则：`references/plot-grammar.md`、`references/checklist.md`。

## 8. 边界

- 只做「样本计数 + 误差线」柱状图，不做统计方法选择/假设检验/复杂机制图/海报美化。
- 无真实材料时输出「材料不足」，不用示例填充。
- 交付前在非作者环境（不同机器/Python 版本）跑一遍 `scripts/selftest.py`。
