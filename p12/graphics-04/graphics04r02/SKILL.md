---
name: sci-bilingual-figure-fixer
description: 科研图「文字修正与中英双语排版」专用 Skill：从来源材料抽取图中文字，逐项核对修正错字/术语/单位/乱码/翻译，按既定双语规则补中英对照并原位重写可编辑 SVG，导出 PNG/PDF 并做证据溯源与期刊参数自检。核心是「改字不改版式、双语同源、每处改字可指回逐字证据」。适用：科研示意图/机制图/数据图/流程图中的文字勘误与中英双语化；不用于统计计算、海报美化或从零数据绘图。
version: 3.0.0
---

# 科研图文字修正与中英双语排版（sci-bilingual-figure-fixer）

## 1. 角色与何时使用

负责「来源图 → 文字清单 → 修正+双语 → 可编辑 SVG → 导出件」的完整链路。判定成功看三点可检验标准：① 图中每一处改字、双语术语都能指回材料逐字片段（locator + quote）；② 只改文字不改版式，箭头/配色/坐标不漂移；③ 交付物同时含可编辑源文件与可打开的导出件，图元与证据通过 `data-evidence-id` 互指。

**何时使用**：题目要求修正科研图中的文字（错字、术语、单位、基因名、乱码、翻译）或补中英双语标注，或需把既有图转成可溯源的双语版。
**不使用**：统计数值计算与统计方法选择、从原始数据表新建统计图、海报美化、纯文字润色。

## 2. 输入契约（先发现，再假设）

运行时原始输入固定为：
- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料（论文 PDF、SVG/位图图件、数据表）由 `case.json` 声明路径或散落在 `/input/` 下。**必须先读实际文件内容，禁止凭文件名或领域标签脑补基因名、术语、单位。** 位图无文本层时用 OCR 或模型视觉读图，并如实标注来源。工作目录 `/app/work/`，产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`，**先原样回填 `case.json` 的 `output_contract` 全部字段**（缺失给 `null`/`[]`，不改名、不删未知键），再增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 0, "height_px": 0, "dpi": null, "color_space": "RGB", "font_check": "rasterized", "tool": "rsvg-convert|inkscape|cairosvg|null", "note": "", "status": "ok|failed"}],
  "provenance": [{"element": "text id", "kind": "text", "evidence_id": "ev_001", "source_ref": "paper.pdf", "mapping": "fix=typo -> 致谢 | Acknowledgements", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "text_fix", "claim": "...", "source_ref": "paper.pdf", "locator": {"page": 3, "anchor": "para 2"}, "quote": "逐字原文", "status": "confirmed|inferred|pending_human|conflict|not_reported", "basis": "text|ocr|visual", "maps_to": ["text id"], "notes": ""}],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "locator": "p3", "used_for": "术语修正"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "contract_keys": [], "text_count": 0, "evidence_count": 0}
}
```

字段语义与双语规则见 `references/`。各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。`figure_spec.json` 是「文字清单 → 图面」的中间规格：改数据/改标签后重跑 `render` 即可重绘。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进，任何中途异常都不留空产物。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial)+/app/work |
| 1 抽取 | 3–7 min | ≤18 | 实际材料 → text_inventory.json + figure_spec.json 模板 |
| 2 改字+双语 | 7–10 min | ≤20 | 材料逐字核对 → 填写 figure_spec.json 的 corrected/zh/en/evidence |
| 3 成图导出 | 10–13 min | ≤10 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 4 复核收尾 | 13–15 min | ≤8 | 产物+清单 → 修复 → 终版 result.json |

脚本均从 Skill 根目录用相对路径调用：
1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也先写 `partial/failed` 骨架。
2. **抽取**：`python scripts/main.py extract ...`，SVG 逐 `<text>` 抽文本、PDF 用 pdftotext、位图标记 OCR 需要，写 `/app/work/text_inventory.json`；随后 `python scripts/main.py prepare ...` 生成 `figure_spec.json` 模板。
3. **改字+双语**：读实际材料，逐条填 `corrected_text / fix_kind / zh / en / evidence_id / source_ref / status`，每条证据写 `evidence_map`（locator+逐字 quote）。
4. **成图**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`（原位改字、双语 tspan、回写 data-* 属性）。
5. **导出自检**：`python scripts/main.py export --svg ...`；`python scripts/main.py validate --result ... --output-dir ...`。
6. **合并收尾**：`python scripts/main.py merge ...`，逐条过 §6 清单，补 limits，置 status。

## 5. 证据溯源与双语规范

- `evidence_map` 每条必须含 `locator`（page/section/anchor）与逐字 `quote`；缺任一者 `validate` 报错。
- `status` 五态：`confirmed`（quote 支持）、`inferred`（合理推断，notes 写推理）、`pending_human`（需人工）、`conflict`（两来源不一致都记录）、`not_reported`（材料未记载，用于显式负向核验「无此术语/无此浓度」）。
- **改字类型** `fix_kind`：`none`（仅双语）/`typo`（错字）/`term`（术语错、逐字直译）/`unit`（单位错）/`number`（数值错，需强证据）/`gene_symbol`（基因/蛋白符号被翻译或改错）/`mojibake`（乱码）/`punct`（全半角、标点）/`translation`（翻译错）/`missing`（漏字）。
- **双语规则**：基因/蛋白符号（TP53、AKT）与缩写（PCR、IgG）双语两端保持不变；术语用领域惯用名而非逐字直译；数字/单位用半角、数值两端一致；缺 CJK 字体时用 font-discovery 找替代并记录替换，无法嵌入则 `font_check="none"` 写 uncertainty。
- 冲突不隐藏；不虚构引用/DOI/数值；缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→文字清单→修正+双语→导出」，不是套模板插画
- [ ] 每处改字、每个双语术语与来源逐字一致，方向/层级/语义不倒置
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 双语两端术语、数值、单位逐项一致，布局规范（zh/en 顺序、字号、间距）
- [ ] 覆盖错字、术语、单位、乱码、图例、子图编号等必要改字点
- [ ] provenance/evidence_map 每条能定位到来源（locator+quote），可独立复核

**使用增益（25）**
- [ ] 改 spec 重跑 render 可重绘，改标签不整张重画
- [ ] 输出可编辑 SVG，`data-evidence-id` 可机器复核
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字清单→改字+双语 的抽取方法可说明（§5）
- [ ] 原位改字不改版式（edit-in-place 而非整图重绘）
- [ ] validate 真实运行（SVG 可解析、产物存在、quote 非空）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图；重复运行结果确定一致
- [ ] 空输入/坏 JSON/缺字体/导出失败如实标注，不编造
- [ ] 异常可识别可处置（errors/degradations 记录）

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 双语规则/字体栈/证据 schema/导出预设可复用
- [ ] 沉淀可分享的案例经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层/位图 → OCR 或模型视觉读图，sources 标「OCR/视觉识别，需人工复核」。
- 缺字体 → font-discovery 找替代并记录；无法嵌入则 `font_check="none"` 写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失/矛盾 → 写 uncertainty；不确定的改字不画或标「推测」，绝不编造基因名/数值/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本

全部只用 Python 标准库（外部渲染器经 subprocess 调用）：
- `python scripts/main.py scaffold|extract|prepare|render|export|validate|merge|pipeline`
- `python scripts/main.py --help`；无子命令打印帮助并退出 0。
- 空输入目录、坏 JSON 均退出 0 并写合法结果；实现见 `scripts/core_impl.py`。
