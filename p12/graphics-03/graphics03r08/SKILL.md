---
name: sci-figure-local-edit
description: 从科研材料（文字、数据表、草图、既有图稿）抽取实体、关系与数据映射，在既有 SVG 上按 base+patch 做定向局部修改（未触碰字节逐字保留），并维护连续版本（version_history 快照、change_log、diff 摘要），完成 PDF/PNG 导出与参数自检。核心强化点是局部修改与连续版本保护，每条科学结论带 locator 与逐字 quote 溯源。适用于机制图、流程图、结构关系图与图表编辑；不用于统计数值计算、海报美化或论文正文写作。
version: 1.0.0
---

# 科研绘图·局部修改与连续版本保护（sci-figure-local-edit）

## 1. 角色与何时使用

负责「来源材料 + 既有图稿 → 局部修改 → 连续版本 → 合规导出件」链路。适用：科研机制图、流程图、结构关系图、图表编辑；以及「在现有图上只改某一处标签/颜色/数值，其余保持原样」的局部修改场景。

不适用：统计数值计算、海报封面版式、艺术插画、论文正文与文献综述。判定成功不看美观，只看四点可检验标准：① 每个实体、关系、数值与单位可追溯到材料或金标准（locator + 逐字 quote）；② 局部修改只动目标元素，未触碰字节逐字保留；③ 每次修改形成可回滚的版本快照，change_log 如实记录；④ 交付物同时含可编辑源文件与合规导出件，缺工具时如实标注而非伪造。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、输出约束（`output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（论文 PDF、数据表、草图、既有 SVG 图稿）由 case.json 指定路径，通常在 `/input/` 下。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补实体、基因名、浓度、时间点或单位。** PDF 无文本层时用 `pdftoppm`/OCR，并在 sources 标注「OCR 识别，需人工复核」。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：包含题目 `output_contract` 的全部字段（缺值填 `null`/`[]`，不改名、不删未知键），并保证以下核心字段齐全：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true,
                              "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 0,
                    "height_px": 0, "dpi": 150, "color_space": "RGB",
                    "font_check": "rasterized", "tool": "", "note": ""}],
  "provenance": [{"element": "n1", "kind": "entity", "evidence_id": "ev_001",
                  "source_ref": "paper.pdf", "mapping": "node label=...",
                  "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "entity", "claim": "...",
                    "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"},
                    "quote": "逐字原文", "status": "confirmed", "basis": "text",
                    "maps_to": ["n1"], "notes": ""}],
  "sources": [{"ref": "paper.pdf", "locator": "p3", "used_for": "机制关系"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "version": 1, "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "version": 0},
  "versions": [{"version": 1, "figure_sha256": "", "diff": ""}]
}
```

字段语义与 patch 语法见 `references/contract-checklist.md`；版本链与局部修改规则见 `references/patch-and-version.md`。各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json + sources/uncertainty 增量 |
| 2 局部修改/成图/导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取实体关系**：`python -B scripts/main.py extract ...` 发现材料并抽取 PDF 文本，写 `/app/work/extraction_report.json`。随后读实际文本，形成可核对清单：实体、关系（激活/抑制/包含/并列/上下游/因果/时序/映射）、数值与单位、图例项。逐条写 `/app/work/evidence_map.json`（locator + 逐字 quote）与 `/app/work/figure_spec.json`，并把来源写回 result.json 的 provenance/sources。
3. **局部修改或生成源文件**：`python -B scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg --input /input --work /app/work`。有 base 图时按 patches 定向修改；无 base 时按 spec 确定性生成分层可编辑 SVG。
4. **导出与自检**：`python -B scripts/main.py export --svg ...`；再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output --input /input`。
5. **合并收尾**：`python -B scripts/main.py merge --result ... --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --out /app/output --work /app/work`，版本 +1、写 version_history 快照、补 limits、置 status。

## 5. 局部修改规范（base + patch）

- `figure_spec.json` 有 `base`（既有 SVG 路径）时，渲染器在 base **原文**上执行 `patches` 定向操作，未命中的选择器写 `errors`/`degradations`，绝不整图重画。
- patch 操作：`set-text`（改文本）、`set-attr`/`set-fill`/`set-stroke`（改属性）、`delete`（删元素）、`append`（往 group 内追加）、`insert-after`（在元素后插入）。
- 选择器优先用 `id`，文本选择器用 `text=原文字`。patch 只能改指定元素，其余字节逐字保留；改数据后重跑 `render` 可复现同一结果。
- 无 base 或 base 不是有效 SVG 时退回 `generate_svg`（按 spec 确定性生成），并在 uncertainty 记录降级原因。

## 6. 连续版本保护规范

- 每次 `merge` 使 `runtime.version` +1，把终版 result.json / figure.svg / figure_spec.json / evidence_map.json 快照进 `/app/output/version_history/vNNNN/`，manifest 记 sha256。
- `change_log` 只追加不覆盖，逐条含 time/version/action/detail；`versions` 记录每版 figure_sha256 与对前版的 `diff 行 +n -m` 摘要。
- 回滚 = 从 `version_history/vNNNN/` 取回对应文件；不要用整图重画冒充「未改动」。

## 7. 证据溯源规范

- `evidence_map` 每条必须含 `locator`（page/section/anchor 结构化定位）与 `quote`（逐字原文）；缺任一者，validate 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、`pending_human`（需人工）、`conflict`（两来源不一致，都记录）、`not_reported`（材料未记载，用于显式负向核验「无浓度/无时间点」）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，图元与证据可机器复核；`basis="ocr"` 时 sources 标「OCR，需人工复核」。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 8. 评分维度对齐与自检清单（逐条勾选）

**科学内容与格式保真（实际效果）**
- [ ] 走通「材料→图稿→导出」，不是套模板插画
- [ ] 每个实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**局部修改能力（使用增益）**
- [ ] base+patch 只改目标元素，未触碰字节逐字保留（selftest 校验）
- [ ] 改 patch/spec 后重跑 render 可复现，输出可编辑 SVG
- [ ] change_log 如实记录人工修改量与返工轮次

**版本保护与可追溯（创新增益）**
- [ ] merge 后 version +1，version_history 快照存在且 manifest 有 sha256
- [ ] versions 含逐版 diff 摘要，回滚路径明确
- [ ] 文字描述→实体关系清单的抽取方法可说明（§7）

**可靠性与诚实降级（可靠体验）**
- [ ] 按本文件步骤可独立完成一次出图，重复运行结果稳定
- [ ] 空输入/坏 JSON/缺字体/缺渲染器时不崩溃，如实标注，不编造
- [ ] `python -B scripts/selftest.py` 退出码 0

**可复用与生态贡献（生态贡献）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/patch 语法/导出预设可复用
- [ ] 提交根目录含 `GITHUB_URL.txt`（第一行为公开链接，5 分提交项）

## 9. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，并在 sources 标注「OCR 识别，需人工复核」。
- 缺字体 → 用 font-discovery 找替代并记录替换；无法嵌入则 `font_check="none"` 并写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 10. 脚本与文件

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py render --spec <spec.json> --svg <out.svg> --input /input --work /app/work`
- `python -B scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python -B scripts/main.py validate --result <result.json> --output-dir <dir> --input /input`
- `python -B scripts/main.py merge --result <result.json> --evidence <ev.json> --spec <spec.json> --out <dir> --work <dir>`
- `python -B scripts/selftest.py`（交付前必须退出码 0）
- `references/contract-checklist.md`、`references/patch-and-version.md`（规范与检查清单）
