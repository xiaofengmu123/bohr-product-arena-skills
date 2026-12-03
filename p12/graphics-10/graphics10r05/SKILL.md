---
name: sci-figure-export-check
description: 从科研材料（文字、数据表、草图、PDF）抽取实体/关系/数据映射，生成分层可编辑 SVG 示意图并规范导出 PNG/PDF，随后对导出件做真实文件检查（magic 字节、宽高、DPI、色彩空间、字体嵌入）。核心强化点是输出契约完整：运行时动态解析 case.json 的 output_contract 并逐字段对齐 result.json，每个阶段动作写入 change_log 形成机器可读审计轨迹；每条科学结论带 locator 与逐字 quote，图元经 data-evidence-id 指回证据。适用于机制图、流程图、结构关系图、图表与「规范导出+文件检查」类任务；不用于统计推断、海报美化或论文正文写作。
version: 2.1.0
---

# 科研绘图·规范导出与文件检查（sci-figure-export-check）

## 1. 角色与何时使用

负责「来源材料 → 可编辑图稿 → 规范导出件 → 文件检查报告 → 契约对齐 result.json」完整链路。
适用：机制图、流程图、结构关系图、概念图、数据图表编辑，以及本赛道 S06「规范导出与文件检查」。
不适用：统计方法选择、海报封面版式、艺术插画、论文正文与文献综述。

判定成功看三点可检验标准：① 图中每个实体、关系、数值、单位都能追溯到材料或金标准；② 图例、配色、
坐标与所依据数据逐项一致，改 spec 后重跑 render 可重绘；③ 交付物同时含可编辑源文件、真实导出件，
且 result.json 逐字段对齐 output_contract，change_log 完整记录每个改动。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（可能嵌套在
  `spec/task_spec/task` 下，也可能出现在 `task.md` 的 fenced JSON 块中）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（PDF、CSV/TSV、JSON、Markdown、位图）由 case.json 指定路径，通常在 `/input/` 下。
**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补实体、基因名、浓度、时间点或单位。**
PDF 用 `pdftotext` 抽取；无文本层时如实标注「OCR/人工复核」。工作目录 `/app/work/`，
最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，**逐字段对齐 case.json 中 output_contract 的全部必填字段**：

- 内置字段：`case_id`、`status`、`primary_outputs`、`editable_source_files`、`export_files`、
  `provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、
  `degradations`、`change_log`、`runtime`、`contract_check`。
- 契约声明的其余字段：已知语义者给真实值，未知者按 `null` 回填并在 `degradations` 说明，
  不得静默省略。
- `contract_check` 记录 `contract_found/source/required_fields/required_files/alignment/
  missing_fields/missing_files`，作为对齐自证。

字段语义与图面语法见 `references/contract.md` 与 `references/export-spec.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + 契约对齐 |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → 文件检查 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → validate → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用，默认 `/input`、`/app/output`、`/app/work`）：

1. **落骨架**：`python -B scripts/main.py scaffold`。读取失败也先写 `status=partial/failed` 骨架，
   contract_check 注明契约来源与必填字段。
2. **抽取实体关系**：`python -B scripts/main.py extract` 发现材料、抽取 PDF/CSV/JSON 文本并写
   `/app/work/extraction_report.json`；用 `python -B scripts/main.py spec-template` 生成空
   figure_spec.json。随后读实际文本，形成可核对清单：实体、关系（激活/抑制/包含/并列/上下游/
   因果/时序/映射）、数值与单位、图例项。每条写 `/app/work/evidence_map.json`（locator + 逐字 quote）
   并填 `/app/work/figure_spec.json`。
3. **生成源文件**：`python -B scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与文件检查**：`python -B scripts/main.py export --svg /app/output/figure.svg`；
   需要单测某文件时用 `python -B scripts/main.py inspect --file <path>`。
5. **合并收尾**：`python -B scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json`，
   再 `python -B scripts/main.py validate --result /app/output/result.json`，修复不一致、补 limits、置 status。
6. **一键机械步骤**：`python -B scripts/main.py run` 等价于 scaffold→extract→（有 spec 时）render/export/merge→validate，
   可重复运行且幂等。

## 5. 证据溯源规范

- `evidence_map` 每条必须含 `locator`（page/section/anchor）与逐字 `quote`；缺任一者 validate 报错。
- 五态：`confirmed`、`inferred`（notes 写推理）、`pending_human`、`conflict`（多来源都记录）、
  `not_reported`（显式负向核验「无浓度/无时间点」）。
- 渲染器把 `evidence_id/source_ref` 写成 SVG 的 `data-evidence-id/data-source-ref`；
  `basis="ocr"` 时 sources 标「OCR，需人工复核」。
- 冲突不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→图稿→导出」，不是套模板插画
- [ ] 每个实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖实体、关系、图例、标注、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 输出契约动态解析并逐字段对齐（非硬编码字段表），contract_check 自证
- [ ] 数据表驱动图例重绘（legend 与 entities/series 同源）
- [ ] 导出前 validate 与导出后文件检查真实运行（magic/尺寸/DPI/色彩空间/字体）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性布局），异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用（见 references/）
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → OCR/pdftoppm，sources 标「OCR 识别，需人工复核」。
- 缺字体 → 用系统 sans-serif 替代并记录；无法嵌入则 `font_check="unchecked"` 并写 uncertainty。
- 缺渲染器 → 保留 SVG，export_files 记 `status=failed + reason`，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 空输入目录/坏 JSON → 退出码 0，写合法 result.json（case_id=unknown），记录 errors/degradations。
- 所有 limitations 写入 uncertainty 与 change_log，不冒充完成；不伪造评测分数与运行结果。

## 8. 脚本与文件

- `scripts/main.py`：薄调度层（子命令见 `--help`），实现见 `scripts/core_impl.py`。
- `scripts/selftest.py`：交付前自检（空输入/坏 JSON/正常流程三例），退出码 0 为通过。
- `references/contract.md`：输出契约对齐规则与字段语义。
- `references/export-spec.md`：图面语法、导出预设、文件检查规则与降级策略。
- 全部只用 Python 标准库；外部渲染器经 subprocess 探测调用。
