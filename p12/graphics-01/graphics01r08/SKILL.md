---
name: figure-style-unifier
description: 为系列科研插图建立单一的视觉契约（visual_contract）与素材对应关系（asset_mapping），并用保真矩阵（fidelity_matrix）在生成前后逐项核对对象、数量、方向与标签；据此调用生图模型统一生成或替换图稿，输出可编辑 SVG、PNG 预览、可复用配置，以及满足 case.json output_contract 的 result.json。适用于多图一致性编排与增量替换；不用于统计数值计算、文献综述或单张海报美化。
version: 1.0.0
---

# 系列科研图素材与风格统一（figure-style-unifier）

## 1. 角色与适用场景

把「一组图稿 + 可用素材 + 参考样式」整理成一套**单一视觉契约**，再据此统一生成系列图，
并在新增/替换图稿时继续沿用已确认的素材与样式规则。判定成功只看四项可检验标准：① 指定
对象、素材及数量准确落实；② 全系列画法、图标、配色、字体一致；③ 原有科学内容、关系
方向、版式方向与对象数量完整保留；④ 实际交付图稿 + 可复用配置 + 满足 output_contract
的 result.json。**不自行创造科学内容**，不把「顶刊风格 / 去 AI 味」当作目标。

## 2. 输入契约

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。
- 其余材料（图稿、对象说明、素材、参考图、样式要求）由 case.json 指定路径，通常在 `/input/` 下。

**必须先读实际文件内容再抽取**，禁止凭文件名或领域标签脑补对象名、数量、关系、浓度、
时间点或单位。图像材料用视觉识读（vision）或 OCR，并如实标注 `basis`；PDF 无文本层时用
OCR 并标注。工作目录 `/app/work/`，产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，并**原样回填** case.json `output_contract` 的全部字段
（缺值给 `null`/`[]`，不改名、不删未知键），另含本包统一字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|insufficient_evidence|failed|ok",
  "primary_outputs": [{"path": "fig1.svg", "kind": "svg"}, {"path": "fig1.png", "kind": "png"}],
  "figures": [{"figure_id": "fig1", "source_ref": "/input/fig1.png",
               "output": {"svg": "fig1.svg", "png": "fig1.png"}, "preserve": {}}],
  "visual_contract": {"path": "visual_contract.json", "schema": "visual-contract/v1",
                      "object_classes": {}, "palette": {}, "typography": {}},
  "asset_mapping": {"path": "asset_mapping.json", "schema": "asset-mapping/v1",
                    "assets": [], "stage_mapping": []},
  "fidelity_matrix": [{"figure_id": "fig1", "dimension": "object|quantity|direction|layout|label",
                       "expected": "...", "observed": "...", "evidence_id": "ev_1",
                       "status": "confirmed|inferred|pending_human"}],
  "evidence_map": [{"id": "ev_1", "claim_kind": "object", "claim": "...",
                    "source_ref": "/input/fig1.png", "locator": {"page": 1, "anchor": "n1"},
                    "quote": "逐字原文", "status": "confirmed", "basis": "vision", "maps_to": ["n1"]}],
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

若 output_contract 用 `style_config` 等不同命名，`finalize` 会把 visual_contract 镜像到这些
占位样式字段；`asset_mapping` 本身即标准字段（见 `scripts/core.py`）。字段语义与图面语法见
`references/style-grammar.md`，交付清单见 `references/contract-checklist.md`。数组为空必须在
对应字段或 `uncertainty` 说明原因，不得静默省略。`status` 诚实：产物齐全且校验通过才 `complete`。

## 4. 核心方法：一份视觉契约 + 一张保真矩阵

- **visual_contract.json**：唯一风格事实源，定义调色板、字体、线宽、箭头，以及每个
  `object_class` 的唯一画法/图标/配色。全系列图共享，禁止单图私改（确需差异写 change_log）。
- **asset_mapping.json**：登记给定素材（`asset_id` + locator/quote + 视觉说明）与图稿→素材
  的 `stage_mapping`，供复用与替换回收。
- **figure_spec.json**：每张图的对象、关系、标签、`counts`、`preserve`（内容不变量）与
  溯源 id，内容由此程序化展开为可编辑 SVG。
- **fidelity_matrix（保真矩阵）**：生成后逐项核对对象/数量/方向/版式/标签，是「内容保留」
  维度的直接证据，见 §6。
- 生图提示词 = **逐字相同的风格块**（由 visual_contract 展开）+ **随图变化的内容块**
  （由 figure_spec 展开），素材一律引用 `asset_id`。

新增/替换图稿时：只改该图的 figure_spec 内容块与对应 stage_mapping，复用既有
visual_contract 与 asset_mapping，不整组重定义。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，单次响应推理 ≤16384 tokens；分四阶段，任何阶段都边做边写。
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤6 | case.json + task.md → result.json(partial) + 目录 |
| 1 抽取登记 | 3–8 min | ≤20 | 实际材料 → evidence_map + figure_spec + visual_contract + asset_mapping |
| 2 生成导出 | 8–12 min | ≤20 | spec + 契约 → 生图模型出 PNG → SVG + 自检 |
| 3 复核收尾 | 12–15 min | ≤18 | 产物 + 清单 → 修复 → 终版 result.json(status) |

脚本从 Skill 根目录用相对路径调用，均只依赖标准库：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/insufficient_evidence` 骨架。
2. **发现材料**：`python -B scripts/main.py inspect ...`，写 `/app/work/inventory.json`；
   再 `python -B scripts/main.py init --work /app/work` 落视觉契约/素材映射模板。
3. **抽取登记**：读实际材料，写 `/app/work/evidence_map.json`（locator + 逐字 quote）、
   `/app/work/figure_spec.json`、`visual_contract.json`、`asset_mapping.json`，
   并把来源与保真矩阵写回 result.json。
4. **生成**：按 §4 组合提示词调用生图模型出 PNG；`python -B scripts/main.py render
   --spec ... --style ... --out /app/output` 产出可编辑 SVG（改 spec 可重绘）。
5. **校验**：`python -B scripts/main.py validate --input /input --result
   /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python -B scripts/main.py finalize --result ... --evidence ...
   --assets ... --style ... --spec ...`，逐条过 §7 清单，修复不一致，置 status。

## 6. 评分维度对齐（本版核心）

每个评分维度在流程中有固定落点，并在 result.json 留下可复核证据：

| 评分维度 | 流程落点 | result.json 证据字段 | 自检项 |
|---|---|---|---|
| 指定对象和素材用对 | 阶段1抽取 | `asset_mapping.assets`、`figures.source_ref`、spec 的 `counts` | §7 A1–A3 |
| 系列图统一 | 阶段2生成 | `visual_contract`（全图共享）、stage_mapping | §7 B1–B3 |
| 内容保留完整准确 | 阶段3复核 | `fidelity_matrix`、`evidence_map`、spec 的 `preserve` | §7 C1–C3 |
| 图稿与配置符合交付 | 阶段3收尾 | `primary_outputs`、result.json 合法性与 `status` | §7 D1–D3 |

`fidelity_matrix` 每条含 `dimension ∈ {object, quantity, direction, layout, label}`、
`expected`（来源值）、`observed`（生成后值）、`evidence_id` 与 `status`；任何
`expected ≠ observed` 都必须标 `status=conflict` 或修复，不得静默。

## 7. 自检清单（逐条勾选，对应评分维度）

**A 指定对象与素材用对**
- [ ] 已读实际材料，未脑补对象名/数量/关系/单位
- [ ] 指定对象全部入 spec，`counts` 与来源逐项相等
- [ ] 每个素材登记 asset_id + locator/quote，`applies_to` 覆盖要求图稿

**B 系列图风格统一**
- [ ] 每个 object class 只有一套画法/图标/配色
- [ ] 所有图共享同一 visual_contract，无单图私改（如需差异已写 change_log）
- [ ] 提示词风格块逐字相同，内容块仅随图变

**C 内容保留完整准确**
- [ ] 生成前后逐项核对 preserve：对象/标签/方向/版式方向/数量不变
- [ ] 未新增/删除/改名材料不存在的对象、浓度、时间点、单位
- [ ] 关键结论/图元带 evidence_id，可指回 evidence_map（locator + 逐字 quote）

**D 图稿与配置符合交付**
- [ ] 实际出图（SVG+PNG），result.json 合法且含 case_id
- [ ] 回填 output_contract 全部字段；status 诚实
- [ ] validate 退出码 0

**E 可靠复用（10）**
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON 退出码 0 且记录 errors；重复运行稳定
- [ ] 改 spec 重跑 render 可重绘；替换图稿沿用既有配置

## 8. 证据溯源规范

- `evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文），缺任一者
  validate 直接报错；渲染的 SVG 图元写 `data-object-id`/`data-evidence-id`。
- `status` 五态：`confirmed`、`inferred`（notes 写推理）、`pending_human`、
  `conflict`（两来源不一致都记录）、`not_reported`（显式负向核验「无浓度/无时间点」）。
- 图片来源标注 `basis=vision` 或 `basis=ocr`（OCR 需人工复核）；冲突不隐藏，不虚构
  引用、DOI、数值。

## 9. 降级与诚实标注

- 缺图文本层 → 用 OCR/视觉识读，sources 标「OCR/视觉识别，需人工复核」。
- 缺字体 → 用系统无衬线替代并记录替换；无法嵌入则 `font_check="none"` 并写 uncertainty。
- 生图失败 → 保留已产出 SVG，`primary_outputs` 记 failed+reason，status=partial，
  不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定对象不画或标「推测」，绝不编造对象名、
  浓度、时间点、单位。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；不伪造
  评测分数与运行结果。

## 10. 脚本与目录

- `scripts/main.py`：scaffold / inspect / init / render / validate / finalize（薄调度层）。
- `scripts/core.py`：确定性实现（发现、契约回填、SVG 渲染、校验、合并）。
- `scripts/selftest.py`：交付前自检（空输入/坏 JSON/全链路/确定性），退出码 0 为通过。
- `references/style-grammar.md`、`references/contract-checklist.md`：语法与清单。

边界：一个 Skill 只解决「系列图一致性」一类任务；没有真实材料时输出
`insufficient_evidence` 并列出缺口，不用示例填充。
