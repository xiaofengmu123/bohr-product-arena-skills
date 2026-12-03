---
name: sci-text-fix-bilingual
description: 科研图稿文字修正与中英双语排版：抽取图内文字并逐字溯源，修正错别字/单位/命名/基因符号后生成中英对照可编辑 SVG，并导出 PNG/PDF。每条修正与译法都带 locator 与逐字 quote；基因名、蛋白质符号与缩写按保护规则不译。适用于科研插图的文字勘误、标签中文化与双语化；不用于统计数值计算、海报美化或整图重画。
version: 2.0.0
---

# 科研图稿文字修正与中英双语排版（sci-text-fix-bilingual）

## 1. 角色与适用场景

负责「原始图稿 → 文字勘误 → 中英双语排版 → 可编辑导出件」的完整链路：抽取图内文字，
逐字核对修正错别字/单位/命名/基因符号/标点，再按双语排版规则生成中英对照版式，
交付分层可编辑 SVG 与可打开的 PNG/PDF。适用：机制图、数据图、流程图、装置图、
显微图等科研插图的文字勘误、标签中文化与双语化。

不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画、论文正文写作。
判定成功不看美观，只看四点可检验标准：① 每条修正/译文都能指回材料逐字片段
（locator + quote）；② 基因名/蛋白质符号/缩写未被翻译改写；③ 图内只改文字，
科学内容与版面几何不被篡改；④ 交付物同时含可编辑 SVG 与合规导出件。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：`case_id`、任务说明、`output_contract`、材料文件路径、修正要求。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（SVG/PDF/位图/文本）由 case.json 指定，通常在 `/input/` 下。**必须先读实际
文件内容，禁止仅凭文件名或领域标签脑补文字、单位、命名。** PDF 可能无文本层；位图
（PNG/JPG 等）无文本层，须标记 OCR 并如实写识别来源。工作目录 `/app/work/`，最终
产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，含题目 `output_contract` 全部字段，并按 list-7 契约
补齐七字段与统一信封：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "ok|partial|insufficient_evidence|input_error",
  "editable_source": {"path": "figure.svg", "format": "svg", "editable": true,
                      "layers": ["layer-source", "layer-corrected", "layer-bilingual"],
                      "text_count": 12, "sha256": "..."},
  "export_artifact": {"png": {"path": "figure.png", "width_px": 1600, "height_px": 1000,
                       "engine": "rsvg-convert|stdlib", "text_layer": true},
                      "pdf": {"path": "figure.pdf", "pages": 1, "vector": true, "engine": "..."}},
  "content_map": [{"kind": "text", "id": "t1", "label": "Recetor", "role": "annotation",
                   "source": {"source_id": "S1", "locator": "source.svg#t1", "quote": "Recetor"}},
                  {"kind": "correction", "id": "corr_001", "target": "t1", "original": "Recetor",
                   "corrected": "Receptor", "issue_kind": "typo", "source": {"source_id": "S1", "locator": "source.svg#t1", "quote": "Recetor"}},
                  {"kind": "translation", "id": "tr_001", "target": "t1", "source_text": "受体",
                   "translation": "Receptor", "term_kind": "standard_term", "protected": false,
                   "source": {"source_id": "S1", "locator": "source.svg#t1", "quote": "Recetor"}}],
  "compliance_checks": [{"id": "svg_editable_text", "required": ">=1", "measured": 12, "verdict": "pass"}],
  "exceptions": [{"item": "png", "reason": "纯标准库兜底无文字层", "impact": "仅作尺寸预览"}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "correction", "claim": "Recetor → Receptor",
                    "source_ref": "S1", "locator": "source.svg#t1", "quote": "Recetor",
                    "status": "confirmed", "basis": "text", "maps_to": ["corr_001"], "notes": ""}],
  "sources": [{"ref": "source.svg", "path": "/input/source.svg", "used_for": "图内文字抽取"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "build", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "contract_keys": []}
}
```

字段语义与修正/译文规则见 `references/contract-checklist.md` 与
`references/bilingual-rules.md`。各数组为空时必须在对应字段或 `uncertainty` 中说明
原因，不得静默省略。**契约以 case.json 的 output_contract 为准逐键回填，未知键保留。**

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求、单次响应 ≤16384 tokens**。分四阶段；任何阶段都不等
收尾才写文件。**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + draft.json 模板 |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → extraction_report.json + draft.json 增量 |
| 2 成图导出 | 7–12 min | ≤20 | draft.json → figure.svg → PNG/PDF → check |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py init --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/input_error` 骨架。
2. **抽取文字**：`python scripts/main.py show ...` 发现材料并抽取 SVG `<text>` / PDF 文本层，
   位图标记 OCR；写 `/app/work/extraction_report.json`。随后读实际文字，形成可核对清单：
   逐条修正（original→corrected + issue_kind + reason）、逐条译文（source_text→translation +
   term_kind + protected），写 `/app/work/draft.json`（模板已由 init 落盘）。
3. **机械校验**：`python scripts/main.py check ...` 校验每条修正/译文带 locator+quote、
   目标 id 存在、保护符号不译；有 FAIL 就回改 draft.json。
4. **生成与导出**：`python scripts/main.py build ...` 渲染分层 SVG（有源 SVG 时 overlay
   原位修正，否则 panel 兜底），导出 PNG/PDF，组装 result.json。
5. **收尾**：`python scripts/main.py selfcheck ...` 复检产物与契约，逐条过 §6 清单，
   修复不一致后置最终 status。交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 5. 证据溯源规范（本包侧重点）

每个关键结论/数值/图元都必须能指回材料逐字片段：

- `evidence_map` 每条必须含 `locator`（page/section/anchor/element-id）与 `quote`（逐字
  原文）；缺任一者，check 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、`not_reported`（材料
  未记载，用于显式负向核验「无浓度/无时间点/无该标签」）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据可机器复核；`basis="ocr"` 时 sources 标「OCR，需人工复核」。
- 冲突不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→勘误→双语排版→导出」，不是套模板贴图
- [ ] 每条修正 original→corrected 与来源一致；每条译文术语/保护符号正确（否定与限定
      强度不被改写，基因名/缩写不被翻译）
- [ ] 图中不出现材料不存在的文字/数值/单位/标签
- [ ] 图例项、配色、标记与来源分类和数值逐项一致
- [ ] 覆盖原文层、修正层、双语层、图例/说明等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 改 draft.json 后重跑 build 能重绘（数据改动可复现）
- [ ] 输出可编辑 SVG（`<text>` 不转曲），改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 图内文字抽取方法可说明（SVG/PDF/OCR 三路径）
- [ ] 修正与译文同源驱动图面（content_map 与 evidence_map 共 id）
- [ ] 导出前合规检查（check/selfcheck）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性布局），异常可识别可处置
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 修正分类词表/保护符号规则/双语排版规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，并在 sources 标「OCR 识别，需人工复核」。
- 缺字体 → 关键标签英文在前、中文入证据映射并记录替换；无法嵌入则写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_artifact 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的文字不写或标「推测」，绝不编造标签/数值/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py init --input /input --out /app/output --work /app/work`
- `python scripts/main.py show --input /input --out /app/output --work /app/work`
- `python scripts/main.py check --input /input --out /app/output --work /app/work`
- `python scripts/main.py build --input /input --out /app/output --work /app/work`
- `python scripts/main.py selfcheck --input /input --out /app/output --work /app/work`
- `python -B scripts/selftest.py`（交付前自检，退出码 0 为通过）

## 9. 边界

- 一个 Skill 只解决「文字修正 + 双语排版」一类任务，不做通用大而全的画图器。
- 没有真实材料时输出「材料不足」与缺口清单，而不是示例填充。
- 示例内容一律标注「示例，非正式案例结果」，不预写正式答案与测试产物。
