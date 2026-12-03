---
name: sci-figure-text-editor
description: 从科研图稿（SVG/PDF/位图）提取全部文字元素，建立 text_inventory.json → plan.json → figure_model.json 三段式可复核中间表示，完成错别字修正、术语规范化与中英双语排版，并导出可编辑 SVG 与 PNG/PDF。每条改动带 locator 与逐字 quote，图元与证据通过 data-evidence-id 互指。适用于科研示意图、流程图、图表中的文字纠错、标签翻译与双语对照；不用于统计绘图、海报美化或论文正文写作。
version: 2.0.0
---

# 科研图稿文字修正与中英双语排版（sci-figure-text-editor）

## 1. 角色与何时使用

负责「来源图稿 → 文字清点 → 修正/双语计划 → 合规导出件」的完整链路：先逐字
提取图面上的全部文字元素并建立中间表示，再做错别字修正、术语规范、中英互译
与双语对照，最后导出可编辑源文件与可打开使用件。判定成功不看美观，只看三点
可检验标准：① 图上每个改动都能追溯到材料或金标准的逐字 quote 与 locator；
② 图形、坐标、连线、配色、图例与来源逐项一致，只改文本层，改数据后可重绘；
③ 交付物同时含可编辑 SVG 与合规导出件，且 result.json 诚实反映完成度。

不适用：统计数值计算、海报封面版式、艺术插画美化、论文正文与文献综述写作。
本包是「文字层编辑」工具：图形元素（线条、箭头、数据点、色块）一律不动。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、输出契约（output_contract）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（SVG/PDF/PNG/JPG/说明文本）由 case.json 指定路径，通常在 `/input/` 下。
**必须先读实际文件内容与 output_contract 原文，禁止仅凭文件名或领域标签脑补
文字、基因名、术语、单位或字段名。** 工作目录 `/app/work/`，最终产物写
`/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`。构建规则：

1. 从 case.json 递归定位 `output_contract`，**原样回填其全部字段**（缺值给
   `null`/`[]`，不改名、不删未知键）；找不到契约时用本包默认字段集兜底
   （见 `references/figure-model.md`）。
2. 增补标准字段：`case_id`、`status`、`primary_outputs`、`editable_source_files`、
   `export_files`、`provenance`、`evidence_map`、`sources`、`uncertainty`、
   `pending_human`、`errors`、`degradations`、`change_log`、`runtime`。
3. `status` 五态：`complete|partial|failed|insufficient_evidence|input_error`；
   材料不足就如实标，不编造数据或结论。

字段语义与中间表示 schema 见 `references/figure-model.md`；排版与降级规则见
`references/rules.md`。各数组为空时必须在 `uncertainty` 中说明原因，不得静默省略。

## 4. 三段式中间表示（本包核心设计）

与「图元抽取型」包的区别：本包把**图面每个文字元素作为一等对象**，走三态：

- `text_inventory.json`（提取态）：图上实际有什么字、坐标、样式、稳定 locator；
- `plan.json`（决策态）：每处要修正/翻译/加双语/保持，附 evidence_id 与 reason；
- `figure_model.json`（终态）：改完后每处文字的最终内容与语言对，供复核与重绘。

改一处文字 = 改 plan.json 一条 edit → 重跑 `apply` → 重跑 `export`；图形层不动。
apply 把 `data-evidence-id`/`data-source-ref` 写回 SVG 文本元素，图元↔证据互指。
完整 schema 见 `references/figure-model.md`。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 提取建模 | 3–7 min | ≤20 | 实际材料 → text_inventory.json + plan.json + evidence_map.json |
| 2 成图导出 | 7–12 min | ≤20 | plan.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

## 6. 具体步骤（脚本均从 Skill 根目录用相对路径调用）

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **提取文字**：`python scripts/main.py extract ...` 发现材料、提取 SVG 全部
   `<text>/<tspan>` 文字，写 `/app/work/text_inventory.json`；位图记 `ocr_needed`，
   由 Agent 读图补 inventory。随后 Agent 读 inventory 与实际图，逐处判定。
3. **生成计划**：`python scripts/main.py model --inventory /app/work/text_inventory.json --plan-out /app/work/plan.json`。
   Agent 填写每条 edit 的 action/new_text/translation/evidence_id/status；每条
   关键改动写 `/app/work/evidence_map.json`（locator + 逐字 quote）。
4. **成图**：`python scripts/main.py apply --plan /app/work/plan.json --svg <源图.svg> --out /app/output/figure.svg --work /app/work`。
5. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --plan /app/work/plan.json --model /app/work/figure_model.json --evidence /app/work/evidence_map.json --work /app/work`，
   逐条过 §9 清单，修复漏改/方向/图例不一致，补 limits，置 status。

## 7. 证据溯源规范

- 每个关键结论/改动/数值/单位都必须指回材料逐字片段：`locator`（结构化定位：
  文件名#文档序索引 或 page/section/anchor）+ `quote`（逐字原文）；缺任一者
  validate 直接报错。
- `status` 五态：`confirmed`（quote 支撑 claim）、`inferred`（合理推断，notes 写
  推理）、`pending_human`（需人工）、`conflict`（两来源不一致，都记录）、
  `not_reported`（材料未记载，用于显式负向核验）。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。
- `basis="ocr"` 时 sources 标「OCR 识别，需人工复核」。

## 8. 文字修正与双语排版规则

要点（详见 `references/rules.md`）：只改文本层不动图形；错别字/符号格式逐处
锁定并原样引用新旧文字；术语用学科标准译名不逐字直译；基因/蛋白符号、缩写、
拉丁学名、化学式、单位、数值、面板字母保持不译；中英混排用字体回退链，目标
环境缺中文字体时英文在前、中文入 evidence_map；`&`/`<`/`>` 在 SVG 源码中正确
转义；英文译长于中文时预留约 1.3–1.5 倍余量，放不下则略缩字号而非撑破布局。

## 9. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「图稿→文字清点→计划→成图→导出」，不是套模板插画
- [ ] 每处文字改动与来源逐字一致（修正≠翻译、双语上下不颠倒、术语不机翻）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位，保护项未被翻译
- [ ] 图形、坐标、连线、配色、图例与来源逐项一致，只改文本层
- [ ] 覆盖错别字、术语、双语对照、单位、面板字母、图注等必要文字元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 改数据后能重绘（改 plan.json 重跑 apply/export）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字清点→计划→成图的三段式中间表示可说明（§4）
- [ ] plan 与 evidence_map 同源驱动重绘（texts 与 evidence 通过 id 互指）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次改图出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 三段式 schema/排版规则/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 10. 降级与诚实标注

- 缺 SVG 只有位图 → 读图建 inventory，`basis=ocr`，sources 标「OCR 识别，需人工复核」。
- 缺文本层 PDF → pdftotext/pdftoppm 提取并标注识别来源。
- 无渲染器（rsvg-convert/inkscape/magick/chromium 全缺）→ 保留 SVG 源文件，
  export_files 记 `failed+reason`，status=partial，不伪造 PNG/PDF。
- 缺中文字体 → 英文在前/中文入 evidence_map，或记录替换字体；无法嵌入则
  `font_check=none` 并写 uncertainty。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体/译文不画或标「推测」，绝不
  编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 11. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py model --inventory <inventory.json> --plan-out <plan.json>`
- `python scripts/main.py apply --plan <plan.json> --svg <in.svg> --out <out.svg> --work <dir>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --plan <plan.json> --model <model.json> --evidence <evidence.json> --work <dir>`
- `python -B scripts/selftest.py`
