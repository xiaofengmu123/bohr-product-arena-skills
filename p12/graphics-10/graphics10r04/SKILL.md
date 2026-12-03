---
name: sci-figure-export-check
description: 从科研材料（文字、数据表、草图）抽取实体、关系与数值映射，生成分层可编辑 SVG 示意图，并完成合规 PNG/PDF 导出与文件级自检。核心强化点是"降级与不确定性显式化"：每条结论带 locator 与逐字 quote，所有 limitations 写入 uncertainty/change_log，缺数据不编造、缺软件不伪造。适用于机制图、流程图、结构关系图、图表及其规范导出与文件检查；不用于统计数值计算、海报美化或论文正文写作。
version: 1.0.0
---

# 科研绘图·规范导出与文件检查（sci-figure-export-check）

## 1. 角色与何时使用

负责「来源材料 → 可编辑图稿 → 合规导出件 → 文件检查」完整链路。判定成功不看美观，
只看可检验标准：① 图中每个实体、关系、数值、单位都能追溯回材料逐字片段；② 图例、
配色、坐标与所依据数据逐项一致，改数据后可重绘；③ 交付物同时含可编辑源文件与可打开的
导出件，且导出参数（尺寸 / DPI / 颜色空间 / 字体）经文件级探针实测记录。

不适用：统计方法选择与数值计算、海报封面版式、艺术插画美化、论文正文写作。

## 2. 输入契约（先发现，再假设）

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、输出约束（`output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（论文 PDF、数据表 CSV/TSV、草图 PNG/SVG、文本）由 `case.json` 指定路径或在
`/input/` 下发现。**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补实体、基因名、
浓度、时间点、单位。** PDF 可能无文本层，此时用 pdftotext/OCR 并如实标注识别来源。
`output_contract` 的**全部字段必须原样回填**：缺值给 `null`/`[]`，不改名、不删未知键。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：含 `case_id`、`status` 与题目 `output_contract`
全部字段，并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|insufficient_evidence|input_error|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized", "tool": "rsvg-convert"},
    {"path": "figure.pdf", "format": "pdf", "color_space": "RGB", "pages": 1,
     "font_check": "embedded", "tool": "rsvg-convert"}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "entity", "claim": "...", "source_ref": "paper.pdf",
     "locator": {"page": 3, "anchor": "para 2"}, "quote": "逐字原文",
     "status": "confirmed", "basis": "text", "maps_to": ["n1"]}
  ],
  "provenance": [
    {"element": "n1", "kind": "entity", "evidence_id": "ev_001",
     "source_ref": "paper.pdf", "mapping": "node label=...", "confirmed": true}
  ],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "used_for": "机制关系"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面语法见 `references/figure-grammar.md`，检查清单见
`references/contract-checklist.md`。各数组为空时必须在对应字段或 `uncertainty` 中说明
原因，不得静默省略。`export_files` 的 `width_px/height_px/dpi/color_space/font_check`
必须是**实测值**（脚本 `validate` 读取文件头/流测得），不是预期值。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json + sources/uncertainty 增量 |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读不到输入也要先写 `status=partial`（缺 case.json 用 `insufficient_evidence`，坏 JSON 用
   `input_error`）骨架。
2. **抽取**：`python scripts/main.py extract ...` 发现材料并抽取 PDF 文本，写
   `/app/work/extraction_report.json`。随后读实际文本/数据表，形成可核对清单：实体、关系
   （激活/抑制/包含/并列/上下游/因果/时序/映射）、数值与单位、图例项。每条写
   `/app/work/evidence_map.json`（locator + 逐字 quote）与 `/app/work/figure_spec.json`，
   并把来源写回 result.json 的 provenance/sources。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`
   （可按契约补 `--dpi/--width/--height`）；再
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --work /app/work`，
   逐条过 §6 清单，修复实体/方向/图例不一致，补 limitations，置 status。

## 5. 证据溯源规范

每个关键结论/数值/图元都必须能指回材料逐字片段：

- `evidence_map` 每条必须含 `locator`（结构化定位：page/section/anchor）与 `quote`
  （逐字原文）；缺任一者 `validate` 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、`not_reported`
  （材料未记载，用于显式负向核验「无浓度/无时间点」）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据可机器复核；`basis="ocr"` 时 sources 标「OCR，需人工复核」。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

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
- [ ] 文字描述→实体关系清单的抽取方法可说明（§5）
- [ ] 数据表驱动图例重绘（legend 与 entities 同源）
- [ ] 导出前合规检查（validate）真实运行，导出参数为实测值

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与不确定性（本版侧重点，缺数据不编造）

- 缺 PDF 文本层 → 用 pdftotext/OCR/pdftoppm，并在 sources 标「OCR 识别，需人工复核」。
- 缺渲染器（rsvg-convert/inkscape/magick/convert/libreoffice 全缺）→ export 退回纯标准库
  栅格化 PNG 与向量 PDF，`tool="stdlib-*-fallback"`，PNG 标注「文本未栅格化」，PDF 标注
  「Helvetica 未嵌入、非拉丁文本可能被替换」，并把降级写入 `degradations` 与 `change_log`。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- **每条 limitation 都必须显式出现在 `uncertainty` 或 `degradations` 中**，并在 `change_log`
  记录动作；不得在 result.json 里冒充 complete；不伪造评测分数与运行结果。
- 无文本材料（纯图）→ 用 read_image 人工看图，图片内容写进 evidence 时标 `basis="image"`，
  且 locator 用文件名+图内位置。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir> [--dpi N] [--width N] [--height N]`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --evidence <ev.json> --spec <spec.json> --work <dir>`
- `python -B scripts/selftest.py`（自检，退出码 0 通过）

实现见 `scripts/core_impl.py`（文件探针、渲染、导出回退、校验）；`main.py` 仅做薄调度。

## 9. 边界

不做"通用大而全"的绘图工具：一个 Skill 只解决「材料→可编辑图→合规导出→文件检查」一类
任务。没有真实材料时输出「材料不足」而不是示例填充；不预写正式答案。交付前在无外部渲染器
的干净环境跑一遍 `selftest.py`，确认标准库回退路径可用。
