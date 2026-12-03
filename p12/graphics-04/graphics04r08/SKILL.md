---
name: sci-bilingual-figure-editor
description: 科研图表的文字修正与中英双语排版 Skill：从案例材料中盘点全部图内文字，按命名、单位、上下标与中英对照排版规则逐条修正，产出可编辑分层 SVG 与 PNG/PDF 导出件，并交付带逐字溯源（locator+quote）的 result.json。适用于科研配图的错别字、单位、基因名、上下标修正与图题/图注/坐标轴双语排版；不用于统计计算、海报美化、艺术插画或论文正文写作。
version: 2.0.0
---

# 科研图表文字修正与中英双语排版

## 1. 角色与适用场景

负责「原始图/材料 → 文字盘点 → 逐条修正 → 双语排版 → 合规导出」完整链路。
判定成功不看美观，只看五点可检验标准：
① 每个改动（before→after）都能指回材料的逐字片段（locator + quote）；
② 图内不存在未修正的错别字、错误单位、错误上下标或被翻译掉的基因/蛋白符号；
③ 图题、图注、坐标轴按中英对照规则排版（中文在前、英文在后）；
④ 交付物同时含可编辑 SVG 源文件与真实 PNG/PDF 导出件；
⑤ result.json 回填题目 output_contract 全部字段并诚实标注缺口。

不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画、论文正文与文献综述。

## 2. 输入契约

运行时固定为 `/input/case.json` 与 `/input/task.md`，材料文件（SVG/PNG/PDF/
数据表/说明）由 case.json 指定路径或直接放在 `/input/` 下。工作目录 `/app/work/`，
最终产物写 `/app/output/`（含 result.json）。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补文字、单位、坐标或基因名。**
栅格图无文本层时必须 pdftoppm/OCR，并在 sources 标「OCR，需人工复核」。

## 3. 输出契约

必须产出 `/app/output/result.json`。基础字段与语义见
`references/contract-checklist.md`：

- 标识与状态：`case_id`、`status`
- 产物清单：`primary_outputs`、`editable_source_files`、`export_files`
- 修正与双语：`corrections`、`bilingual_pairs`
- 溯源：`provenance`、`evidence_map`
- 自检与材料：`checks`、`sources`
- 缺口与降级：`uncertainty`、`pending_human`、`errors`、`degradations`
- 记录：`change_log`、`runtime`

若 case.json 含 `output_contract`，其全部键必须原样回填（缺值给 `null`/`[]`，
不改名、不删未知键），并写入 `runtime.contract_keys` 供 validate 核对。

## 4. 修正与双语排版规则

执行 `references/typesetting-rules.md` 全部规则，摘要：
- 图题/图注/表题：中英对照，中文在前、英文在后；英文缩写首次出现补全全称。
- 坐标轴：物理量名称（中文或符号）/单位，中间用 `/`；数值等差额；刻度值向内。
- 曲线图只保留横纵轴、不要外框；横纵比 5:4；原点上必须有值；数据点用空心符号。
- 上下标与单位：CO₂、10⁻⁶、µM、mg/mL；基因斜体、蛋白直体。
- 符号与缩写（TP53、PD-L1、PCR、IgG）任何语言都不翻译；术语用标准译名，不逐字直译。
- 只改指定文字，其余排版、配色、箭头、位置不变；底层数据错误必须重画，不改字掩盖。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**；**前 3 分钟内必须先落盘一版 result.json
（status=partial），之后只做增量改进，绝不裸奔到收尾才写产物。**

| 阶段 | 时间 | 输入 → 输出 |
|---|---|---|
| 0 骨架 | 0–3 min | case.json+task.md → result.json(partial)+/app/work |
| 1 盘点 | 3–7 min | 材料 → text_inventory.json + 修正计划 |
| 2 修正排版 | 7–12 min | 修正计划 → 编辑 SVG → check → 导出 PNG/PDF |
| 3 复核收尾 | 12–15 min | 产物+清单 → 修复 → 终版 result.json |

步骤（脚本从 Skill 根目录用相对路径调用）：
1. `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
2. `python scripts/main.py extract --input /input --out /app/output --work /app/work`，
   读 `/app/work/text_inventory.json` 盘点每个 `<text>` 及其 role。
3. 依据盘点逐条修正 SVG（改标签不整图重画），并把每处改动写成
   `/app/work/edit_log.json`（corrections / bilingual_pairs，含 before→after、rule、
   locator、quote）。栅格图先 OCR 再重建为分层 SVG；无源 SVG 时用
   `python scripts/main.py render --spec <spec.json> --svg /app/output/figure.svg`
   从结构化 spec 重建（改 spec 重跑即可重绘）。
4. `python scripts/main.py check --svg <svg> --inventory /app/work/text_inventory.json
   --out /app/work/check_report.json`
5. `python scripts/main.py export --svg <svg> --out /app/output --work /app/work`
6. `python scripts/main.py merge --result /app/output/result.json
   --edit-log /app/work/edit_log.json --inventory /app/work/text_inventory.json
   --checks /app/work/check_report.json --work /app/work --output-dir /app/output`
7. `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`

## 6. 证据溯源规范

每个关键修正/双语项都必须指回材料逐字片段：`quote`（逐字原文）+ `locator`
（结构化定位，SVG 用元素 id 与坐标）。缺任一者 validate 直接报错。status 五态：
`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`。
冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 7. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→盘点→修正→排版→导出」，不是套模板插画
- [ ] 每处修正 before→after 与来源一致（方向不反、不新增不存在的文字）
- [ ] 图中无未修正错别字/错误单位/错误上下标，基因与缩写不被翻译
- [ ] 图题/图注/坐标轴中英对照齐全，中文在前、英文在后
- [ ] corrections/bilingual_pairs/evidence_map 每条可独立复核

**使用增益（25）**
- [ ] 改 SVG 标签无需整图重画（可编辑文本层）
- [ ] 改 spec 重跑 render 可重绘（数据/文字驱动）
- [ ] 改 edit_log 重跑 merge 可更新溯源
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字盘点→规则检查脚本真实运行（extract / check）
- [ ] 双语规则以可复用清单沉淀（references/typesetting-rules.md）
- [ ] 导出前 check/validate 真实运行

**可靠体验（10）**
- [ ] 按本文件可独立完成一次出图
- [ ] 重复运行稳定，异常可识别可处置
- [ ] 缺数据/缺渲染器/缺字体时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 规则清单/检查项/导出预设可复用
- [ ] 沉淀案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 8. 降级与诚实标注

- 栅格图无文本层 → OCR/pdftoppm，sources 标「OCR，需人工复核」。
- 无渲染器 → 保留 SVG，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 缺字体 → 记录替换或 font_check="none"，写 uncertainty。
- 材料缺失/矛盾 → 写 uncertainty；不确定文字不写或标「推测」，绝不编造。
- 空输入 → 退出 0，写合法 partial 结果并说明缺口。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成。

## 9. 脚本

全部只用 Python 标准库（外部渲染器经 subprocess 调用）：
- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py check --svg <svg> --inventory <json> --out <report.json>`
- `python scripts/main.py export --svg <svg> --out /app/output --work /app/work`
- `python scripts/main.py validate --result <result.json> --output-dir /app/output`
- `python scripts/main.py merge --result <result.json> --edit-log <edit_log.json> ...`
- `python scripts/selftest.py`

## 10. 边界与维护

- 一个 Skill 只解决「科研图表文字修正 + 中英双语排版」一类任务，不做通用大而全。
- 无真实材料时输出「材料不足」，不用示例填充。
- 外部渲染器依赖：rsvg-convert（推荐）、inkscape、cairosvg、ImageMagick 任一即可；
  全部缺失时诚实降级，不阻塞 SVG 源文件交付。
