---
name: relationship-diagram-fixer
description: 校正并重排科研关系图（机制图/通路图/流程图的箭头校正与版面重排）：从原图 SVG 与材料抽取实体和有向关系，对照 ground truth 逐条校正箭头方向与类型，分层重排版面，渲染可编辑可溯源的分层 SVG，导出 PNG/PDF，并逐字段对齐 case.json 的 output_contract 输出 result.json（含 change_log）。适用：关系图/机制图/通路图的箭头方向校正、箭头类型修正、版面重排、可编辑图源交付；不适用：统计数值计算与方法选择、海报封面版式、艺术插画美化、论文正文写作。
version: 2.0.0
---

# 关系图箭头校正与版面重排（relationship-diagram-fixer）

## 1. 角色与何时使用

负责「原图 → 图元清单 → 校正模型 → 重渲染 → 合规导出」的完整链路：从输入
关系图中抽取实体与有向关系，逐条对照 ground truth 校正**箭头方向与类型**
（激活≠抑制、方向不倒置），再按分层布局**重排版面**（改坐标不改语义），交付
可编辑源文件与可打开导出件。判定成功只看三点可检验标准：① 每条校正后的箭头
方向/类型都能追溯到材料或 case.json 的逐字片段；② 重排只移动位置、不改变任何
from/to/type，且几何回读证明方向未变；③ result.json 逐字段对齐 output_contract
且含完整 change_log。

不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画美化、论文正文与
文献综述。**不代画材料中不存在的实体/关系**——无证据的箭头校正不是失败，而是
应当拒画并如实上报。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料/原图文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料（原图 SVG/PDF/PNG、校正指令、来源文本）由 case.json 指定路径，通常在
`/input/` 下。**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补实体、基因名、
浓度、时间点或单位。** PDF 无文本层时用 pdftoppm/OCR 并如实标注来源。工作目录
`/app/work/`，最终产物写 `/app/output/`（含 result.json）。

`output_contract` 有四种可能形状：`dict`、`list[str]`、`list[{name}]`、缺失。
`init-result` 全部容错处理（见 §3 与 references/contract-checklist.md）。

## 3. 输出契约（本包侧重点）

必须产出 `/app/output/result.json`：**逐字段镜像** case.json 的 `output_contract`
（dict 用其键、list 用每项字符串或 `{name}` 的 name；缺值给 `null`/`[]`/`{}`，
不改名、不删键），并固定增补可复核字段 `status`、`sources`、`uncertainty`、
`pending_human`、`errors`、`degradations`、`runtime`、`null_reasons`、`change_log`。
默认 schema（契约缺失时）与字段语义见
references/contract-checklist.md §1–§3。各数组为空时必须在 `null_reasons` 或
`uncertainty` 中说明原因，不得静默省略。

`change_log` 至少记录：骨架落盘、每条箭头校正（from/to/type 从什么改成什么 +
证据 id）、导出后端与降级、finalize 终态。**不记录任何伪造的评测分数或运行结果。**

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=running/partial），之后只做
增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(running) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 原图 + ground truth → extraction_report + evidence_map + correction_model |
| 2 校正重排 | 7–12 min | ≤20 | correction_model → figure.svg → PNG/PDF → verify |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本从 Skill 根目录用相对路径调用，见 §8）：

1. **落骨架**：`python scripts/main.py init-result --input /input --out /app/output --work /app/work`。
   读失败也要先写 `status=running/partial` 骨架（脚本已容错 BOM/坏 JSON/坏编码）。
2. **发现原图**：`python scripts/main.py discover ...` 读回原图 SVG 图元清单
   （nodes/edges/方向/标记）与材料文本，写 `/app/work/extraction_report.json`。
3. **Agent 亲写校正模型**：对照 ground truth 逐条判定哪条边方向错/类型错/多余，
   写 `/app/work/evidence_map.json`（locator + 逐字 quote）与
   `/app/work/correction_model.json`（entities + relations + evidence）。这是
   agent-in-the-loop 核心步骤，不交给脚本。
4. **重渲染**：`python scripts/main.py render --model /app/work/correction_model.json --svg /app/output/figure.svg --work /app/work`。
5. **回读核对**：`python scripts/main.py verify --model ... --svg ... --report /app/work/verify.json`，
   箭头方向几何 + marker 语义核对；失败则修模型重渲染，**绝不手补 SVG 骗过检查**。
6. **导出**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`。
7. **合并收尾**：`python scripts/main.py finalize --result /app/output/result.json --evidence ... --model ... --verify ... --export /app/work/export_records.json --svg /app/output/figure.svg`，
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。

## 5. 证据溯源规范

每个关键结论/数值/图元/箭头校正都必须指回材料逐字片段：

- `evidence_map` 每条含 `locator`（文件 + 页/节/行）与 `quote`（逐字原文）；
  缺任一者，`validate` 直接报错。
- 状态五态：`confirmed` / `inferred`（notes 写推理）/ `pending_human` /
  `conflict`（两来源不一致都记录）/ `not_reported`（显式负向核验）。
- 渲染器把 `evidence_id`/`source_ref`/`quote` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`/`data-evidence-quote`，图元与证据可机器复核。
- 冲突不隐藏；不虚构引用、DOI、数值、基因名、浓度、时间点、单位。

## 6. 自检清单（逐条可勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「原图 → 校正模型 → 重渲染 → 导出」，不是套模板插画
- [ ] 每条校正后的箭头方向与类型和 ground truth 一致（抑制≠激活、方向不倒置）
- [ ] 图中不出现材料不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与关系类型逐项一致（legend 与 edges 同源）
- [ ] 覆盖实体、关系、图例、方向、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 correction_model.json 重跑 render）
- [ ] 输出可编辑 SVG，改标签/位置不整张重画
- [ ] change_log 如实记录每条箭头校正与返工轮次

**创新增益（15）**
- [ ] 原图图元清单 → 校正模型 的抽取方法可说明（§5）
- [ ] 关系表驱动图例重绘（legend 与 relations 同源）
- [ ] 导出前回读核对（verify）真实运行，篡改方向必被抓

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次校正出图
- [ ] 重复运行稳定产出（确定性布局）
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，sources 标「OCR 识别，需人工复核」。
- 缺字体/渲染后端 → 用降级链 rsvg-convert → inkscape → cairosvg → 纯标准库兜底，
  每次后端失败记入 export_records；无法嵌入字体则 `font_check="none"` 写 uncertainty。
- 导出失败 → 保留 SVG 源文件，export_files 记 `failed` + reason，status=partial，
  不伪造 PNG/PDF。
- 缺 ground truth → 无法判定哪些箭头错，status=partial，写 uncertainty，
  不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本与调用

从 Skill 根目录调用（相对路径），全部只用 Python 标准库（外部渲染器经
subprocess 调用）：

- `python scripts/main.py init-result --input /input --out /app/output --work /app/work`
- `python scripts/main.py discover --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --model <model.json> --svg <out.svg> --work <dir>`
- `python scripts/main.py verify --model <model.json> --svg <in.svg> --report <verify.json>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir> --name figure`
- `python scripts/main.py finalize --result <result.json> --evidence <evidence_map.json> --model <model.json> --verify <verify.json> --export <export_records.json> --svg <figure.svg>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python -B scripts/selftest.py`

图面语法见 references/figure-grammar.md，契约与自检清单见
references/contract-checklist.md。边界与维护：一个 Skill 只解决「关系图箭头
校正与版面重排」这一类任务，不扩展到统计图表数值计算或海报美化。
