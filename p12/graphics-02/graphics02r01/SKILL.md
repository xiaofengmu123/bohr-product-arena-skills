---
name: traceable-relation-editor
description: 科研关系图（机制图、通路图、流程图、结构包含图）的箭头校正与版面重排。从来源材料抽取实体、关系、方向、层级与数值，以证据溯源为硬约束——每条结论带 locator 与逐字 quote、evidence_map 细粒度分级（entity/relation_type/relation_direction/hierarchy/value_unit/arrow_correction/negative 等），渲染为分层可编辑 SVG（图元带 data-evidence-* 双向互指），回读核对箭头尖端几何方向与符号语义（激活=三角、抑制=钝杠、间接/未明=虚线+?），确定性分层布局避免重叠交叉，导出 300dpi PNG 与矢量 PDF，最终交付满足 output_contract 的 result.json。用于「从论文/材料画机制图或修正错误关系图」的任务；不用于统计数值计算、海报美化或论文正文写作。
version: 3.0.0
---

# 科研关系图·箭头校正与版面重排（traceable-relation-editor）

## 1. 角色与适用场景

负责「来源材料 → 实体关系表 → 可溯源分层 SVG → 合规导出件」的完整链路。核心
目标不是美观，而是**科学正确性可被审稿人核验**：实体、箭头方向、关系类型、
层级、数值单位逐项可溯源到来源材料，同时交付可编辑主源与可打开导出件。

适用：机制图/通路链/实验流程/结构包含图的**生成**；已有错误关系图的**箭头
校正与版面重排**。判断（实体识别、关系类型、方向、取舍）由 Agent 亲自完成；
脚本只做解析、校验、渲染、回读、导出。

不适用：统计图表的数值计算与方法选择、海报/封面版式、艺术插画美化、论文正文
写作。**不代画材料里不存在的关系**——无引文拒画是特性，不是失败。

成功只看三点可检验标准：① 每个实体、关系、方向、层级都能追溯到材料的逐字
片段；② 箭头方向/符号语义与材料一致且几何可机器复核；③ 布局清晰不重叠，交付
可编辑 SVG 主源 + PNG 预览 + 矢量 PDF。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：案例标识、任务说明、材料路径、图面约束、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料（论文 PDF、文本、已有 SVG/草图）由 case.json 指定路径，通常在 `/input/`
下。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

**先读实际文件内容，禁止仅凭文件名或领域标签脑补实体、基因名、方向、浓度、
时间点或单位。** case.json 的 `output_contract` 必须原样回填全部键（未知键不改
名、不删除，缺值填 `null`/`[]`）。PDF 无文本层时用 pdftoppm/OCR 并如实标注
`basis:"ocr"`。

## 3. 输出契约

必须产出 `/app/output/result.json`：含 `case_id`（缺失填 `unknown`）、
`status`（`complete|partial|failed|insufficient_evidence|input_error`），
原样回填 `output_contract` 全部字段，并增补标准字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "partial",
  "editable_source_files": [{"path": "figure.svg", "kind": "svg",
                             "layers": true, "editable_text": true}],
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 2000,
                    "height_px": 1510, "backend": "…", "font_check": "rasterized"},
                   {"path": "figure.pdf", "format": "pdf", "vector": true}],
  "rendered_preview": "figure.png",
  "provenance": [{"element": "edge-r1", "kind": "relation",
                  "evidence_id": "ev_r1", "mapping": "e1 activates e2",
                  "confirmed": true}],
  "evidence_map": [{"id": "ev_r1", "claim_kind": "relation_direction",
                    "claim": "…", "source_ref": "paper.pdf",
                    "locator": {"file": "paper.pdf", "page": 3, "line": 12},
                    "quote": "逐字原文", "status": "confirmed",
                    "maps_to": ["r1"], "conflicts_with": []}],
  "verification_report": {"pass": 0, "fail": 0, "warn": 0,
                          "detail": "/app/work/verify.json"},
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf",
               "used_for": "实体与关系抽取"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面语法见 `references/evidence-grammar.md` 与
`references/contract-checklist.md`。各数组为空时必须在对应字段或 `uncertainty`
说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段都不等收尾才写文件；
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进**。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial)+/app/work |
| 1 抽取建模 | 3–7 min | ≤20 | 实际材料 → sources_index + model.json(evidence_map) |
| 2 渲染核对 | 7–12 min | ≤20 | model.json → figure.svg → verify → PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也要先写合法 partial/failed 骨架。
2. **建来源索引**：`python -B scripts/main.py extract --input /input --work /app/work`。产出 `sources_index.json`（各文件 sha256、章节/页/行文本），供逐字引文子串核验。
3. **抽取实体关系（Agent 亲自，勿交给脚本）**：基于索引逐句过材料，写 `/app/work/model.json`——实体表、关系表（from/to/type/direction）、组、逐条 evidence_map（每条带 locator + 逐字 quote，粒度见 §5）。硬规则：无引文的关系不进表；方向未明写 `unknown`；同义词合并记 uncertainty；数值/单位进 label 逐字保真。
4. **画前校验**：`python -B scripts/main.py check --model /app/work/model.json --index /app/work/sources_index.json`。error 必须修（渲染器拒收）；warning 是合法科学状态，带进 result.json，不许靠编造修复。
5. **渲染**：`python -B scripts/main.py render --model /app/work/model.json --svg /app/output/figure.svg --report /app/work/layout.json`。产出分层 `node-*`/`edge-*`/`group-*`/`legend`，图元带 `data-evidence-id/-claim-kind/-locator/-quote`。
6. **回读核对**：`python -B scripts/main.py verify --model /app/work/model.json --svg /app/output/figure.svg --report /app/work/verify.json`。检查覆盖、符号语义、**箭头尖端几何落在语义目标一侧**、包含、图例、证据互指。失败则修模型重渲染重核对，**绝不手补 SVG 骗过检查**。
7. **导出**：`python -B scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`（rsvg-convert→inkscape→cairosvg→纯标准库光栅化兜底，逐件记 backend）。
8. **合并与收尾**：`python -B scripts/main.py merge --result /app/output/result.json --model /app/work/model.json --verify /app/work/verify.json --export /app/work/export_records.json --out /app/output`；再 `python -B scripts/main.py validate --result /app/output/result.json --case /input/case.json --output-dir /app/output`。逐条过 §6 清单，修复方向/图例/契约不一致，补 limits，置 status。

## 5. 证据溯源规范（本版侧重点：证据溯源强化）

- `evidence_map` 每条必须含 `locator`（file+page/section/line 至少两项）与
  `quote`（逐字原文）；关系证据缺任一者 check 直接报错拒画。negative/not_reported
  证据 quote 可为空（其目的正是记录「材料未记载」）。
- `claim_kind` 细分为 13 种：`entity`、`entity_synonym`、`relation`、
  `relation_type`、`relation_direction`、`hierarchy`、`temporal`、`value_unit`、
  `legend`、`layout_constraint`、`style_rule`、`arrow_correction`、`negative`。
  箭头校正决策用 `arrow_correction` 记录 before/after 与依据。
- `status` 六态：`confirmed` / `inferred`（notes 写推理链）/ `pending_human` /
  `conflict`（conflicts_with 互指）/ `not_reported` / `ocr_uncertain`。
- **逐字子串核验**：`check` 用 sources_index 的归一化语料对每条 quote 做
  `normalize(quote) in normalize(corpus)`，不满足报 `quote_not_verbatim`。
- 渲染器把 evidence_id/claim_kind/source_ref/locator/quote 写成 SVG 的
  `data-*` 属性，图元与证据双向互指（`maps_to` ↔ `data-evidence-id`）。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（箭头/关系/版面）**
- [ ] 走通「材料→关系表→渲染→回读→导出」，不是套模板插画
- [ ] 每条关系方向/类型/层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 箭头尖端几何落在语义目标一侧（verify marker_geometry 全 pass）
- [ ] 图上不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与关系类型逐项一致；布局无重叠交叉、画布不裁剪
- [ ] provenance/evidence_map 每条可定位到来源，可独立复核

**使用增益（可复现/可编辑）**
- [ ] 改 model.json 重跑 render 可重绘（确定性布局）
- [ ] 输出可编辑 SVG，改标签不整张重画（分层 + data-* 自描述）
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（证据溯源强化）**
- [ ] evidence_map 细粒度分级（13 种 claim_kind），一条断言一条证据
- [ ] quote 逐字子串由脚本核验（非自律），negative 负向核验留痕
- [ ] 回读核对箭头几何方向 + 符号语义真实运行

**可靠体验（诚实降级）**
- [ ] 按本文件步骤可独立完成一次出图；重复运行稳定（固定布局确定性）
- [ ] 缺数据/缺渲染器/导出失败如实标注，不编造
- [ ] 前 3 分钟内先落盘 partial 骨架，异常可识别可处置

**生态贡献（复用与沉淀）**
- [ ] 说明、依赖（纯标准库）、路径、边界与维护信息齐全
- [ ] 符号约定/布局/导出预设/证据语法可复用（见 references/）
- [ ] 沉淀可分享的案例与经验，不预写正式答案

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → pdftoppm/OCR，sources 标「OCR 识别，需人工复核」，evidence
  标 `basis:"ocr"`/`status:"ocr_uncertain"`。
- 缺外部渲染器 → export 降级链 rsvg-convert→inkscape→cairosvg→纯标准库
  PNG 光栅化 + 最小矢量 PDF 兜底；非 ASCII 文本在兜底位图中以占位呈现，逐件记
  backend 与 note。
- 渲染/导出失败 → 保留 SVG 主源，export_files 记 failed+reason，status=partial，
  不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的方向画 `unknown`（虚线+?）不猜；
  不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录用相对路径调用，全部只用 Python 标准库（外部渲染器经 subprocess
调用，缺失时降级）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py extract --input /input --work /app/work`
- `python -B scripts/main.py check --model <model.json> --index <sources_index.json>`
- `python -B scripts/main.py render --model <model.json> --svg <out.svg> --report <layout.json>`
- `python -B scripts/main.py verify --model <model.json> --svg <in.svg> --report <verify.json>`
- `python -B scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python -B scripts/main.py merge --result <result.json> --model <model.json> --verify <verify.json> --export <export_records.json> --out <dir>`
- `python -B scripts/main.py validate --result <result.json> --case /input/case.json --output-dir <dir>`
- `python -B scripts/selftest.py`

详见 `references/evidence-grammar.md` 与 `references/contract-checklist.md`。
