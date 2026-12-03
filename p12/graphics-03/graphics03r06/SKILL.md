---
name: sci-figure-patcher
description: 对科研图稿执行可复核的局部修改并做连续版本保护。把既有 SVG/PNG/PDF 或绘图脚本解析为结构化中间表示 figure_model.json，将修改请求编译为可审计的编辑计划 plan.json，按计划做最小改动（surgical patch）或确定性重渲染，保留原始版本、记录版本清单与变更日志并支持回滚，最终交付可编辑源文件与导出件。适用于科研图的改字、改色、改数值、局部增删与版本管理；不用于从零统计计算、海报美化或论文正文写作。
version: 2.0.0
---

# 科研图稿局部修改与连续版本保护（sci-figure-patcher）

## 1. 角色与何时使用

负责「既有图稿 → 可复核的局部修改 → 版本受保护的交付件」这条链路。输入通常是一份
已有图（SVG、PDF、PNG）或绘图脚本，外加一个局部修改请求；输出是只改动目标内容、其余
内容与版式规则保持不变的新版图，以及完整、可回滚的版本链。判定成功不看美观，只看四项
可检验标准：① 修改只落在请求范围内，未请求的内容（文字、数值、方向、层级、配色、坐标）
逐项保持；② 每次改动都能由 plan.json 的 before/after 逐条复核，并指回材料逐字片段；
③ 原始版本与新版本均保留，版本清单、变更日志、内容哈希齐全，可回滚到任意历史版本；
④ 交付物含可编辑源文件与真实可打开的导出件，result.json 满足案例 output_contract。

不适用：从零做统计推断与统计方法选择、海报封面版式、论文正文与文献综述、把整图重画当
作「局部修改」。用户没有明确要求重构整体布局时，一律走局部修改路线，不得扩大改动范围。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、修改请求说明、材料文件路径、输出约束（output_contract）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（原图 SVG/PDF/PNG、绘图脚本、数据表）由 case.json 指定路径，通常在 `/input/`
下。**必须先读实际文件内容**，禁止仅凭文件名或领域标签脑补标签、数值、方向、单位。
PDF 无文本层时用 `pdftotext`/`pdftoppm`，并如实标注识别来源。工作目录 `/app/work/`，
最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`。除 `case_id` 与案例 output_contract 声明的全部字段
（缺值给 `null`/`[]`，不改名、不删键）外，至少含以下字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 0, "height_px": 0,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized", "tool": "", "note": ""}
  ],
  "figure_model": {"path": "/app/work/figure_model.json", "sha256": "", "element_count": 0},
  "edit_plan": {"path": "/app/work/plan.json", "sha256": "", "operation_count": 0},
  "versions": {"manifest": "versions/manifest.json", "current": "v2", "count": 2,
               "rollback_to": "v1"},
  "provenance": [],
  "evidence_map": [],
  "sources": [],
  "uncertainty": [],
  "pending_human": [],
  "errors": [],
  "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面语法见 `references/figure-model.md` 与 `references/contract-checklist.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 中间表示与编辑计划（本包重点）

本包与「直接改 SVG 文本」的关键差别：任何修改都先落到两份结构化中间产物，再做图面变更，
使「改了什么、为什么改、是否越界」可被机器复核。

- `figure_model.json`：把原图解析成**可机器核对的图元模型**（schema `figure-model/1`）。
  SVG 逐元素记录 `model_id`、`tag`、`role`（entity/relation/label/axis/legend/decoration）、
  文本、关键几何与样式属性，并保留完整 DOM 树与 `nsmap`，供确定性重渲染；脚本类材料记录
  语言与源文件哈希；位图记录像素尺寸并标注「无矢量文本层」。每条关键图元带
  `source_ref`/`locator`/`quote` 证据。
- `plan.json`：把修改请求编译成**可审计的编辑操作清单**（schema `edit-plan/1`）。每条操作
  含 `id`、`target`（model_id）、`field`（`text`/`attr.<name>`/`style.<prop>`/`add`/`remove`）、
  `before`、`after`、`rationale` 与 `evidence_id`；并有 `intent`（用户请求逐字）、
  `must_preserve`（必须保持）与 `allowed_to_change`（允许改动）两栏，作为越界判定基准。

执行原则：能「surgical patch」的（改字、改色、改数值、改样式）直接对源文件做受限替换，
未触及的字节保持不变；涉及增删元素或重排结构的（add/remove），从 figure_model 确定性
重渲染。两条路径都在改动前把原版快照入版本库。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；**前 3 分钟内必须先落盘一版 `result.json`
（status=partial），之后只做增量改进**。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 建模 | 3–7 min | ≤20 | 实际原图/脚本 → figure_model.json + plan.json + sources/uncertainty |
| 2 改图保版 | 7–12 min | ≤20 | plan.json → 新版 figure.svg → 版本清单 → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复越界/方向/图例 → 终版 result.json |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **发现与建模**：`python -B scripts/main.py discover ...` 扫描材料；再
   `python -B scripts/main.py model --source <原图或脚本> --work /app/work` 生成
   `figure_model.json`。逐条读实际文本，确认实体、方向（激活≠抑制、上下游不倒置）、
   数值与单位、图例项，把证据写进 `figure_model.json` 与 `evidence_map.json`。
3. **编辑计划**：`python -B scripts/main.py plan --model ... --work /app/work --out /app/work/plan.json`
   生成计划模板，填入操作并写明 `must_preserve`/`allowed_to_change`。
4. **应用与保版**：`python -B scripts/main.py apply --source <原图> --plan ... --model ... --out-figure /app/output/figure.svg --versions-dir /app/output/versions --work /app/work`。
5. **导出与自检**：`python -B scripts/main.py export --svg ... --out /app/output --work /app/work`；
   再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python -B scripts/main.py merge --result ... --evidence ... --model ... --plan ...`，
   逐条过 §7 清单，回填 output_contract 与版本信息，置 status。

## 6. 证据溯源与最小改动规则

- 每个关键结论/数值/图元必须能指回材料逐字片段：`locator`（结构化定位）+ `quote`（逐字
  原文），缺任一 validate 报错。`status` 五态：`confirmed`/`inferred`/`pending_human`/
  `conflict`/`not_reported`，与参考包一致。
- 每次局部修改都要记录 `before`/`after` 与 `rationale`；修改后逐项核对「未请求内容是否
  漂移」，非目标文字、结构、图元、方向、配色、线宽发生漂移即判本轮失败，保留修改前版本，
  不把新版提升为当前版。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 7. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「原图→建模→计划→局部修改→版本→导出」，不是套模板重画整图
- [ ] 每个实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中不出现材料中不存在的标签/数值/时间点/单位；未请求内容逐项保持
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 版本链完整：原始版、修改版、manifest、change_log 齐全，可回滚
- [ ] provenance/evidence_map 每条都能定位到来源，plan.json 每条可独立复核

**使用增益（25）**
- [ ] 改数据后能重跑（改 plan 重跑 apply；或改 model 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画（surgical patch 保持未触及字节）
- [ ] change_log 如实记录修改量与返工轮次

**创新增益（15）**
- [ ] figure_model.json / plan.json 中间表示真实落盘且可被 validate 校验
- [ ] before/after 最小 diff 驱动图例与图元修改（legend 与 entities 同源）
- [ ] 版本保护（哈希快照 + 回滚）真实运行，导出前合规检查真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次局部修改与回滚
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 图元模型/编辑计划/版本清单规范可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 8. 降级与诚实标注

- 缺 PDF 文本层 → 用 pdftotext/pdftoppm，并在 sources 标注「OCR/位图识别，需人工复核」。
- 缺字体 → 找替代并记录替换；无法嵌入则 `font_check="none"` 并写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，status=partial，不伪造
  PNG/PDF。
- 位图 PNG 无矢量文本层 → 不硬抠文字；只在模型里标注需重建的区域，交人工确认。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造标签/数值/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造
  评测分数与运行结果。

## 9. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 探测调用）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py discover --input /input --work /app/work`
- `python -B scripts/main.py model --source <file> --work /app/work`
- `python -B scripts/main.py plan --model <model.json> --work /app/work --out <plan.json>`
- `python -B scripts/main.py apply --source <file> --plan <plan.json> --model <model.json> --out-figure <figure.svg> --versions-dir <dir> --work <dir>`
- `python -B scripts/main.py render --model <model.json> --svg <out.svg>`
- `python -B scripts/main.py export --svg <figure.svg> --out <dir> --work <dir>`
- `python -B scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python -B scripts/main.py merge --result <result.json> --evidence <evidence.json> --model <model.json> --plan <plan.json> --work <dir>`

详细字段语义与检查清单见 `references/figure-model.md`、`references/contract-checklist.md`。
