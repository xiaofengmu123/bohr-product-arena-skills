---
name: sci-figure-patcher
description: 从科研材料（文字、数据表、草图或既有 SVG）解析实体、关系与数据映射，对示意图执行定点局部修改（按元素 ID 打补丁），维护连续版本与逐条 change_log，并完成 PDF/PNG 导出与确定性自检。强化方向：可复现性——同一输入两次运行产物逐字节一致，交付前运行 scripts/selftest.py 验证。适用于机制图、流程图、结构关系图、图表编辑与局部修订；不用于统计数值计算、海报美化或论文正文写作。
version: 2.1.0
---

# 科研示意图局部修改与连续版本保护（sci-figure-patcher）

## 1. 角色与何时使用

负责「来源材料 → 可编辑图稿 → 局部修订 → 合规导出件」的完整链路：抽取科学实体与关系，
按确定性图形语法布局，对既有 SVG 做按 ID 的定点补丁，保证图例/颜色/坐标与数据逐项一致，
交付分层可编辑源文件、连续版本与可打开使用的导出件。适用：机制图、流程图、结构关系图、
概念示意图、图表编辑与局部修订。

不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画美化、论文正文与文献综述。
判定成功不看美观，只看三点可检验标准：① 图中每个实体、关系、数值、单位都能追溯到材料
或金标准；② 图例、配色、坐标与所依据数据逐项一致，改数据后可重绘，改标签只动目标元素；
③ 交付物同时含可编辑源文件、合规导出件与诚实的结果契约，且同一输入重复运行产物一致。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（若有）、
  局部修改指令（`patches`/`edits`/`modifications` 键或独立 `patches.json`/`edits.json`）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（论文 PDF、数据表、草图、既有 SVG）由 case.json 指定路径，通常在 `/input/` 下。
**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补实体、基因名、浓度、时间点或单位。**
PDF 解析用 `pdftotext`；无文本层时用 `pdftoppm`/OCR，并在 sources 标注「OCR，需人工复核」。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：包含题目 `output_contract` 全部键（缺失键用 `null`/`[]`
回填，不改名、不删未知键），并增补本包字段。核心结构：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.v2.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.v2.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.v2.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized", "tool": "rsvg-convert",
     "status": "ok", "note": ""}
  ],
  "provenance": [
    {"element": "n2-label", "kind": "patch", "evidence_id": "ev_003",
     "source_ref": "case.json", "mapping": "text: Gene B -> Gene C",
     "version": "v2", "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_003", "claim_kind": "label", "claim": "Gene B 改为 Gene C",
     "source_ref": "case.json", "locator": {"anchor": "instructions.patches[0]"},
     "quote": "逐字原文", "status": "confirmed", "basis": "text", "maps_to": ["n2-label"]}
  ],
  "sources": [{"ref": "case.json", "path": "/input/case.json", "locator": "patches[0]",
               "used_for": "局部修改依据"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"step": 1, "action": "scaffold", "detail": "", "version": "v1"}],
  "version_history": [
    {"version": "v1", "input": null, "output": "base.svg", "action": "base", "parent": null},
    {"version": "v2", "input": "base.svg", "output": "figure.v2.svg", "action": "patch", "parent": "v1"}
  ],
  "runtime": {"case_keys": [], "task_keys": [], "deterministic": true}
}
```

字段语义与图面语法见 `references/figure-grammar.md`，逐条检查项见
`references/contract-checklist.md`。各数组为空时必须在对应字段或 `uncertainty`
中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + patches.json/figure_spec.json + sources/uncertainty 增量 |
| 2 成图/打补丁导出 | 7–12 min | ≤20 | base.svg + patches.json（或 figure_spec.json）→ 新版本 SVG → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **检查材料**：`python -B scripts/main.py inspect --input /input --out /app/output --work /app/work`，
   建立 SVG 可编辑清单（id/evidence_id/attr 摘要）与补丁线索，写 `/app/work/inspection_report.json`。
3. **抽取与建证据**：读实际文本，形成可核对清单（实体、关系：激活/抑制/包含/并列/上下游/因果/
   时序/映射、数值与单位、图例项）。每条写 `/app/work/evidence_map.json`（locator + 逐字 quote）。
4. **局部修改**：已有 SVG 时写 `/app/work/patches.json`，运行
   `python -B scripts/main.py patch --base <svg> --patches <patches.json> --out /app/output --svg-out figure.v2.svg --work /app/work`；
   无 SVG 需重绘时写 `figure_spec.json`，运行 `render`。
5. **导出与自检**：`python -B scripts/main.py export --svg <in.svg> --out /app/output --work /app/work`；
   再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python -B scripts/main.py merge --result ... --evidence ... --spec ... --patches ...`，
   逐条过 §9 清单，修复实体/方向/图例不一致，补 limits，置 status。

## 5. 局部修改规范

- 只改目标元素：每个补丁按 `id` 定点命中（`text`/`attr`/`style` 三种），其余字节尽量原样保留。
- 补丁后重新 XML 解析确认良构；失败回滚该补丁并记录 `failed`，不破坏整图。
- `old` 值可选；给出则核对，不一致记 `mismatch` 但仍按新值应用，透明可复核。
- 改数据后重绘走 `render`（spec 驱动，图例与实体同源）；改个别标签走 `patch`（最小改动）。

## 6. 连续版本保护

- 原文件只读，从不覆盖；输出新版本 `figure.svg → figure.v2.svg → figure.v3.svg`。
- `version_history` 记录父子关系；`change_log` 记录每次动作与 success/fail 计数。
- 输出路径与源文件同路径时 `patch` 直接拒绝（版本保护），不静默覆盖。

## 7. 确定性与自检（本包强化方向）

- 无随机数；元素 ID、布局、颜色由排序 + 内容哈希纯函数决定。
- JSON 固定 `sort_keys=True` 序列化；SVG 与 result.json 同输入逐字节一致。
- `result.json` **不写墙钟时间**（change_log 用 `step`/`version` 序号），换取逐字节复现。
- 交付前必须运行 `python -B scripts/selftest.py`，退出码 0 为通过：它会构造最小 demo，
  完整跑两遍管线并逐字节比对，验证契约、局部修改、版本保护、确定性与降级诚实。

## 8. 证据溯源

- `evidence_map` 每条必须含 `locator`（结构化定位：page/section/anchor）与
  `quote`（逐字原文）；缺任一者 `validate` 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、`not_reported`（材料未记载，
  用于显式负向核验「无浓度/无时间点」）。
- 图元写 `data-evidence-id`/`data-source-ref`，与 evidence_map/sources 互指，可机器复核。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 9. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→图稿→导出」，不是套模板插画
- [ ] 每个实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖实体、关系、图例、标注、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画（patch 定点替换）
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字描述→实体关系清单的抽取方法可说明（§5/§8）
- [ ] 数据表驱动图例重绘（legend 与 entities 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（selftest.py 验证逐字节一致），异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

## 10. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，并在 sources 标注「OCR 识别，需人工复核」。
- 缺渲染器/导出失败 → 保留 SVG 源文件，`export_files` 记 `failed`+reason，status=partial，
  不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 11. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py inspect --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py patch --base <in.svg> --patches <patches.json> --out /app/output --svg-out <out.svg> --work /app/work`
- `python -B scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python -B scripts/main.py export --svg <in.svg> --out /app/output --work /app/work`
- `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python -B scripts/main.py merge --result <result.json> --evidence <evidence_map.json> --spec <figure_spec.json> --patches <patch_report.json> --work /app/work`
- `python -B scripts/selftest.py`

实现见 `scripts/core_impl.py`；语法与清单见 `references/`。

## 12. 边界

- 一个 Skill 只解决一类任务：示意图局部修改 + 版本保护；不做通用大而全。
- 没有真实材料时输出「材料不足」并列出缺口，不填充示例、不预写正式答案。
- 交付前在非作者环境（不同机器/不同 Python 版本）跑一遍 `selftest.py`。
