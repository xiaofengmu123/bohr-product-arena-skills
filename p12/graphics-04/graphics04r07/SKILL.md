---
name: sci-figure-bilingual-fixer
description: 科研图「文字修正与中英双语排版」Skill。从来源图稿（SVG/PDF/位图/说明材料）抽取全部文字元素，建立 text_inventory → plan → figure_model 可复核中间表示，完成错别字、术语、单位、上下标、乱码、基因符号的修正与中英双语对照，原位重写可编辑 SVG 并导出真实 PNG/PDF，按 case.json 的 output_contract 完整回填 result.json（含 case_id/status/sources/uncertainty/change_log）。本版强化鲁棒性：空输入、坏 JSON、坏编码、缺参数、超大文件、缺字体/渲染器均优雅降级不崩溃。适用于科研示意图/流程图/数据图/机制图文字纠错与双语化；不用于统计计算、海报美化或论文正文写作。
version: 4.0.0
---

# 科研图文字修正与中英双语排版（sci-figure-bilingual-fixer）

## 1. 角色与何时使用

负责「来源图稿 → 文字清点 → 修正/双语方案 → 可编辑 SVG → 导出件 → result.json」全链路。
判定成功只看三点可检验标准：① 每处修正与翻译都能指回来源元素 id 与逐字 quote
（locator + quote）；② 只改文本层不动图形，箭头/坐标/配色/图例不漂移；③ result.json
逐键对齐 case.json 的 output_contract，且 change_log 如实记录每一步。

**何时使用**：题目要求修正科研图中的文字（错别字、单位符号、上下标、乱码、基因符号、
翻译）或补中英双语标注，或把既有图转成可溯源双语版。
**不使用**：统计数值计算与方法选择、从原始数据新建统计图、海报美化、论文正文。

## 2. 输入契约（先发现，再假设）

运行时原始输入固定为：
- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`（字段来源）。
- `/input/task.md`：题目总体要求与评分维度。

材料（SVG/PDF/PNG/JPG/说明文本/数据表）由 case.json 声明路径或散落在 `/input/` 下。
**必须先读实际文件内容与 output_contract 原文**，禁止凭文件名或领域标签脑补文字、
基因名、术语、单位或字段名。工作目录 `/app/work/`，产物写 `/app/output/`（含 result.json）。

**鲁棒性铁律**（本版核心强化，见 §5）：所有输入读取都容错——BOM、GBK/GB18030/坏编码、
坏 JSON、空目录、超大文件均降级为合法结果，绝不抛异常崩溃。

## 3. 输出契约

必须产出 `/app/output/result.json`。构建规则：

1. **契约键原样回填**：递归定位 case.json 的 `output_contract`（兼容 `outputContract`/
   `contract`/`result_schema`/`output`，含 `required`+`properties` 的 schema 形态），
   全部字段缺值给 `null`/`[]`/`{}`，不改名、不删未知键。
2. **list-7 兜底**：`case_id`、`status`、`editable_source`、`export_artifact`、
   `content_map`、`compliance_checks`、`exceptions`（graphics 赛道平台口径）。
3. **信封增补**：`primary_outputs`、`editable_source_files`、`export_files`、
   `provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、
   `degradations`、`change_log`、`runtime`。

关键字段形状（详见 `references/contract-checklist.md`）：
- `editable_source`：`{path, format:"svg", editable:true, layers[], text_count, sha256}`
- `export_artifact`：`{png:{path,width,height,dpi,engine,text_layer}, pdf:{path,pages,vector,engine}}`
- `content_map`：`text`/`correction`/`translation` 三类条目，`id` 与 SVG 元素 id 一一对应
- `evidence_map`：每条必含 `locator` + `quote`（逐字），缺任一者 validate 报错

`status` 五态：`complete`/`partial`/`failed`/`insufficient_evidence`/`input_error`；
材料不足就如实标，不编造数据或结论。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分五阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤18 | 材料 → text_inventory.json + plan_template.json + 证据增量 |
| 2 改字+双语 | 7–10 min | ≤20 | 逐字核对 → 填写 plan.json 的 corrected/translation/evidence |
| 3 成图导出 | 10–13 min | ≤10 | plan.json → figure.svg → PNG/PDF → validate |
| 4 复核收尾 | 13–15 min | ≤8 | 产物+清单 → 修复 → 终版 result.json(status) |

脚本均从 Skill 根目录用相对路径调用：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
   （读不到 case.json 也先写 partial/failed 骨架）。
2. **抽取**：`python scripts/main.py extract ...`，SVG 逐 `<text>/<tspan>` 抽字、PDF 用
   pdftotext、位图标记 `ocr_needed`；再 `python scripts/main.py prepare --inventory ...`
   生成待填写的 plan 模板。
3. **改字+双语**：读实际图与材料，逐条填 `corrected_text / correction.kind / translation
   / evidence_id / status`，每条证据写 `/app/work/evidence_map.json`（locator+quote）。
4. **成图**：`python scripts/main.py apply --plan /app/work/plan.json --svg <源图.svg> --out /app/output/figure.svg`
   （原位改字、双语 tspan、回写 data-evidence-id / data-fix-kind / data-status）。
5. **导出自检**：`python scripts/main.py export --svg ...`；`python scripts/main.py validate --result ... --output-dir ...`。
6. **合并收尾**：`python scripts/main.py merge ...`，逐条过 §8 清单，补 limits，置 status。

## 5. 鲁棒性铁律（本版侧重点）

| 场景 | 处置（全部退出码 0，写合法 result.json） |
|-|-|
| 空输入目录 | `case_id=unknown`、`status=input_error`，uncertainty 说明，不抛异常 |
| 坏 JSON | 容错降级为 `{}`，errors/degradations 记录，继续处理其余材料 |
| 坏编码（BOM/GBK） | 按 utf-8-sig→utf-8→gb18030→big5→latin-1 顺序容错读取 |
| 缺参数 | `--input/--out/--work` 缺省 `/input`、`/app/output`、`/app/work` |
| 超大文件 | 单文件 >16MB 跳过并写 degradation，不整包失败 |
| 坏 SVG | XML 解析失败改用正则兜底抽字；apply 失败保留最小 SVG 并记录 |
| 缺 pdftotext | 标「OCR/视觉复核」，不伪造文本层 |
| 缺渲染器 | 保留 SVG，export_files 记 `failed+reason`，不伪造 PNG/PDF |
| 缺 CJK 字体 | font-family 回退链 + uncertainty 记录，font_check 如实标注 |

保证：`scaffold`/`extract`/`apply`/`export`/`merge` 任何异常都被捕获并落到合法结果；
`validate` 是唯一返回非 0 的子命令（明确校验失败信号，而非崩溃）。同一输入两次运行
结果确定一致（无随机数、排序稳定、文件名固定）。

## 6. 文字修正与双语排版规则

要点（详见 `references/bilingual-rules.md`）：只改文本层不动图形；错别字/单位/上下标/
斜体/标点逐处锁定并原样引用新旧文字；术语用学科标准译名不逐字直译；基因/蛋白符号、
缩写、拉丁学名、化学式、单位、数值、面板字母保持不译；主语言保留原字号原位置，
副语言字号约 0.75–0.8 倍、`<tspan dy>` 另起一行、浅灰区分层级；`&`/`<`/`>` 在 SVG
源码中正确转义；英文过长先缩副行字号，仍放不下则保持原位并写 uncertainty。

## 7. 证据溯源

- 每个关键结论/修正/译文/数值/单位都必须指回材料逐字片段：`locator`（文件名#元素 id
  或 page/section/anchor）+ `quote`（逐字原文）；缺任一者 validate 直接报错。
- `status` 五态：`confirmed`（quote 支撑）/`inferred`（合理推断，notes 写推理）/
  `pending_human`（需人工）/`conflict`（两来源不一致都记录）/`not_reported`（显式负向核验）。
- 冲突不隐藏；不虚构引用/DOI/数值；缺失写 pending_human 或 not_reported。

## 8. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→文字清点→修正/双语→SVG→导出」，不是套模板插画
- [ ] 每处修正/翻译带 locator + 逐字 quote，可独立复核
- [ ] 图中不出现材料不存在的基因名/浓度/时间点/单位；上下标、单位、斜体逐项正确
- [ ] 图形/坐标/连线/配色/图例不动，只改文本层
- [ ] 覆盖错别字、术语、单位、乱码、图例、子图编号等必要改字点
- [ ] provenance/evidence_map 每条能定位到来源

**使用增益（25）**
- [ ] 改 plan.json 重跑 apply/export 可重绘，改标签不整张重画
- [ ] 输出可编辑 SVG，data-evidence-id 可机器复核
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字清点→plan→成图的三段式中间表示可说明（§4/§6）
- [ ] plan 与 evidence_map 同源驱动重绘（texts 与 evidence 通过 id 互指）
- [ ] validate 真实运行（契约键、SVG 可解析、PNG/PDF 签名、quote 非空）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次改图出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/缺渲染器时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 契约卡/修正词表/双语排版参数/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 9. 降级与诚实标注

- 缺 PDF 文本层/位图 → OCR 或模型视觉读图，sources 标「OCR/视觉识别，需人工复核」。
- 缺字体 → font-family 回退链并记录替换；无法嵌入则 `font_check="none"` 写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 `failed+reason`，status=partial，不伪造 PNG/PDF。
- 材料缺失/矛盾 → 写 uncertainty；不确定的修正不画或标「推测」，绝不编造基因名/数值/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 10. 脚本

从 Skill 根目录用相对路径调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold|extract|prepare|apply|export|validate|merge|pipeline`
- `python scripts/main.py --help`（无子命令打印帮助并退出 0）
- `python -B scripts/selftest.py`（自检，覆盖空输入/坏 JSON/坏编码/缺参数/超大文件/正常出图）
- 实现见 `scripts/core_impl.py`（契约归一化、SVG 抽取/排版、导出、校验、合并）
