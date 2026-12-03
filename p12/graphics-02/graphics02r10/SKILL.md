---
name: relgraph-conserving-fixer
description: 关系图「箭头校正与版面重排」专用 Skill。以「内容守恒 + 证据门控」为核心：先对输入 SVG 做内容指纹（节点标签/文本/边端点多重集哈希），再对照 ground truth 逐边审计（方向倒置、激活/抑制等端点语义），只有 confirmed/inferred 证据的校正才自动应用，pending_human 保留原样；随后确定性分层重排并独立回读校验（内容守恒 + 箭头几何 + 计划一致性），交付分层可编辑 SVG 与满足 output_contract 的 result.json。适用于机制图、通路图、流程图、结构关系图的箭头校正与版面重排；不用于统计数值计算、海报美化或论文正文写作。
version: 3.0.0
---

# 关系图：守恒-审计-重排（relgraph-conserving-fixer）

## 1. 角色与何时使用

把「已有关系图 + 权威关系说明」变成「箭头正确、版面清晰、内容守恒、可复核」的修正图。
适用：机制图、信号通路图、流程图、结构关系图的**箭头校正**（方向倒置、激活/抑制/结合/
包含等端点语义）与**版面重排**（交叉、重叠、对齐、留白）。

不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画美化、论文正文与文献综述。

判定成功不看美观，只看四点可检验标准：① 校正后每条边方向与类型都能指回 ground truth
或材料原文（locator + 逐字 quote）；② **内容守恒**：节点 id 与标签多重集在重排前后不变
（机器验证），不丢、不增、不篡改实体；③ 版面重叠与边交叉减少且可量化（layout_report
前后对比）；④ 交付可编辑 SVG + 真实导出件 + 满足 output_contract 的 result.json。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（若有）、可能的
  权威关系说明（`ground_truth` / `relationships` / `relations` / `edges` / `graph`）。
- `/input/task.md`：题目总体要求与评分维度。

原图（SVG/PNG/PDF）由 case.json 指定路径，通常在 `/input/` 下。**必须先读实际文件再
校正**，禁止凭文件名或领域标签脑补节点、关系、箭头方向、浓度、时间点或单位。SVG 用
脚本解析；无文本层的位图/PDF 用 pdftoppm/OCR 或模型视觉读取，并在 sources 标注
「OCR/视觉识别，需人工复核」。工作目录 `/app/work/`，产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：包含 `case_id`，**原样回填** case.json
`output_contract` 的全部字段（dict 用其键、list 用每项的字符串或 `{name}`，缺值给
`null`/`[]`，不改名、不删未知键），并增补本包统一字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
                    "dpi": 300, "tool": "rsvg-convert", "ok": true, "note": ""}],
  "corrections": [{"id": "e1", "action": "flip", "before": {"from": "n1", "to": "n2", "kind": "inhibits"},
                   "after": {"from": "n2", "to": "n1", "kind": "inhibits"},
                   "evidence_id": "ev_001", "gate": "confirmed"}],
  "layout_report": {"summary": {}, "crossings": 0},
  "content_fingerprint": {"before": {"node_id_hash": "", "node_label_hash": ""}},
  "evidence_map": [{"id": "ev_001", "claim_kind": "arrow_direction", "claim": "",
                    "source_ref": "paper.pdf", "locator": "p.3 Table 1", "quote": "逐字原文",
                    "status": "confirmed", "basis": "text", "maps_to": ["e1"]}],
  "provenance": [{"element": "e1", "kind": "edge", "evidence_id": "ev_001",
                  "source_ref": "paper.pdf", "mapping": "edge from=n2 to=n1 kind=inhibits",
                  "version": "v1", "confirmed": true}],
  "verification_report": {"pass": 0, "fail": 0, "warn": 0},
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面/箭头语法见 `references/relation-grammar.md`，交付清单见
`references/contract-checklist.md`。各数组为空必须在对应字段或 `uncertainty` 说明原因，
不得静默省略。`status` 诚实：产物齐全且 verify 无 fail、无 pending_human、无导出失败才可
`complete`。

## 4. 核心架构：守恒 → 审计 → 重排 → 回读（本版侧重点）

本包与「直接改 SVG」的差异在于：把**不破坏原图科学内容**提升为硬约束，校正只作用于
被证据门控批准的边。

1. **守恒（fingerprint）**：`fingerprint` 解析输入 SVG 得到 graph_model，并对节点标签、
   节点 id、边端点计算多重集 SHA-256，得到内容指纹——这是"preservation contract"。
2. **审计（audit）**：从 case.json/materials 抽取 ground truth（每条边带证据），
   `audit` 逐边裁决 `keep/flip/retype/flip+retype/rewire/add/remove/undecidable`，
   并做证据门控：`confirmed` 自动应用、`inferred` 应用但标注、`pending_human` 保留原样。
3. **重排（render）**：确定性分层布局（最长路径 + 重心排序）重排，渲染为分层可编辑
   SVG，每条边带 `data-from/to/kind/corrected/evidence-id` 溯源属性。
4. **回读（verify）**：独立重解析输出 SVG，校验 ① 内容守恒（节点 id 与标签多重集不变、
   指纹一致）② 箭头几何（marker 与 kind 语义一致）③ 计划一致性（confirmed 校正已落图）。
   任何 fail 都不得置 `complete`。

与「先渲染后校验」的单向管线不同，本包是**双闸**：渲染前有证据门控闸（无证据不改），
渲染后有回读守恒闸（改了内容必失败）。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 解析审计 | 3–7 min | ≤20 | 原图 + ground truth → graph_model/fingerprint/audit/evidence 增量 |
| 2 重排导出 | 7–12 min | ≤20 | audit → figure.svg → PNG/PDF → verify |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用；评测环境根目录为 /skills/weekly-skill，
若 CWD 不在根目录先 `cd /skills/weekly-skill`）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/insufficient_evidence` 骨架；**不依赖脚本**，脚本失败
   时 Agent 亲笔写同款骨架。
2. **发现与指纹**：`python scripts/main.py inspect ...` 写 `/app/work/inventory.json`；有输入
   SVG 时 `fingerprint --svg <原图> --model /app/work/graph_model.json --fp /app/work/fingerprint.json`。
3. **抽取 ground truth**：读实际材料，写 `/app/work/ground_truth.json`（nodes/edges，每条
   边带 evidence.quote/locator/source/status），然后
   `python scripts/main.py audit --model ... --ground /app/work/ground_truth.json --audit-out /app/work/audit.json`。
4. **重排渲染**：`python scripts/main.py render --model ... --audit /app/work/audit.json --svg /app/output/figure.svg --layout /app/work/layout.json`。
5. **导出与回读**：`python scripts/main.py export --svg ... --out /app/output --work /app/work`；
   `python scripts/main.py verify --model ... --audit ... --fp ... --svg ... --verify-out /app/work/verify.json`。
6. **合并收尾**：`python scripts/main.py finalize --result /app/output/result.json --audit ... --fp ... --verify ... --export /app/work/export_records.json`，
   逐条过 §6 清单，修复方向/类型/图例不一致，补 uncertainty/limits，置 status。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 已读实际材料与 ground truth，未脑补节点/关系/方向
- [ ] 每条校正有 before/after/evidence_id/gate，可独立复核
- [ ] 校正后边方向与类型逐条等于 ground truth（抑制≠激活、方向不倒置、包含≠并列）
- [ ] 内容守恒：节点 id 与标签多重集前后一致，材料不存在的对象/浓度/时间点不出现
- [ ] 图例、箭头端点语义、子图编号等必要图面元素齐全
- [ ] provenance/evidence_map 每条都有 locator + 逐字 quote

**使用增益（25）**
- [ ] 改 ground_truth 或 graph_model 重跑 audit/render 可重绘
- [ ] 输出可编辑 SVG，改标签/箭头不整张重画
- [ ] change_log 如实记录校正数、返工轮次与人工修改量

**创新增益（15）**
- [ ] 「守恒→审计→重排→回读」方法可说明（§4）；内容指纹可机器复核
- [ ] 证据门控 + 几何回读双闸真实运行（verify 子命令）
- [ ] layout_report 量化交叉/重叠，前后可对比

**可靠体验（10）**
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON/缺 ground_truth 均退出码 0 且诚实记录，重复运行字节一致
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] SKILL.md + 两个 references + 三个脚本说明、依赖、路径、边界齐全
- [ ] 箭头语义表、分层布局、导出链、契约镜像逻辑可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 7. 降级与诚实标注（本版侧重点）

缺数据、无法判定、工具缺失时**必须显式降级，禁止编造**：

- **证据门控阶梯**：`confirmed` 才自动应用；`inferred` 应用但写 uncertainty；`pending_human`
  （多余边、端点未知、两来源冲突）**不自动应用**，原样保留并交人工。
- **来源不可读**：PNG/PDF 无文本层或 SVG 解析失败 → OCR/视觉识别，sources 标
  `basis=ocr/vision` +「需人工复核」，写入 degradations。
- **导出失败**：无 rsvg-convert/inkscape/cairosvg/magick 时保留 SVG 源文件，export_files
  记 `ok=false`+reason，status=partial，不伪造 PNG/PDF。
- **缺字体**：找替代并记录；PNG 文本栅格化标 `rasterized`，无法嵌入时如实写 uncertainty。
- **材料缺失/矛盾**：写 uncertainty/pending_human；不确定的箭头不画箭头（灰虚线）并标
  「待人工」，绝不编造方向、类型、标签、浓度、时间点或单位。
- **状态诚实**：所有 limitations 写入 uncertainty 与 change_log；不伪造评测分数与运行结果；
  缺 case_id 时 status=insufficient_evidence。

## 8. 脚本与边界

- `scripts/main.py`：scaffold / inspect / fingerprint / audit / render / export / verify /
  finalize / pipeline（薄调度层）。
- `scripts/engine.py`：确定性实现（io / contract / svgparse / fingerprint / audit / layout /
  render / readback / export / merge）。
- `scripts/selftest.py`：交付前自检（空输入/坏 JSON/全链路/确定性/dict+list 契约镜像）。
- `references/relation-grammar.md`、`references/contract-checklist.md`：规则与清单。

边界：一个 Skill 只解决「关系图箭头校正与版面重排」一类任务；没有真实材料时输出
`insufficient_evidence` 与缺口清单，不填示例内容；不预写正式答案。
