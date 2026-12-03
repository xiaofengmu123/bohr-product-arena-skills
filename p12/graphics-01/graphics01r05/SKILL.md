---
name: figure-series-contract
description: 把系列科研插图整理成可复用、可审计的风格系统：先读输入契约并逐字段对齐 output_contract（以 change_log 全程记录每次回填与修改），再登记素材对应关系与样式配置（design tokens），据此统一生成/替换系列图稿，保持对象画法、图标、配色、字体一致，同时保留原图科学内容、方向与数量；输出可编辑 SVG、PNG 预览、asset_mapping、style_config、evidence_map 与满足 output_contract 的 result.json。适用于多图一致性编排与增量替换；不用于统计数值计算、文献综述或单张海报美化。
version: 2.0.0
---

# 系列科研图的素材、风格与契约统一（figure-series-contract）

## 1. 角色与适用场景

把「一组图稿 + 可用素材 + 参考样式」整理成一套可复用风格系统，再据此产出统一系列图，并在新增/替换图稿时继续沿用已确认的素材与样式规则。

成功不看美观，只看四点可检验标准：① 案例指定对象、素材及数量准确落实；② 全系列画法、图标、配色、字体一致；③ 原有科学内容、关系方向、版式方向与对象数量完整保留；④ 实际交付图稿 + 可复用配置 + 逐字段对齐 output_contract 的 result.json。**不自行创造科学内容**，不把「顶刊风格 / 去 AI 味」当作目标。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料（图稿、对象说明、可用素材、参考图、样式要求）由 case.json 指定路径，通常在 `/input/` 下。**必须先读实际文件再抽取**，禁止凭文件名或领域标签脑补对象名、数量、关系、浓度、时间点或单位。图片材料用视觉识读（vision）或 OCR 读取并如实标注 `basis`；PDF 无文本层时用 OCR 并标注。工作目录 `/app/work/`，产物写 `/app/output/`（含 result.json）。

## 3. 输出契约（核心：字段逐一对齐 output_contract）

`/app/output/result.json` 顶层 = **case_id + status + 回填后的 output_contract 全部字段 + 本包统一字段**。回填规则（`scripts/main.py contract` 可重放）：

- **逐字段**：从 case.json 的 `output_contract` 解析字段名（支持 `{字段: 描述}`、`{properties+required}` 的 schema、`{字段: {type/required}}` 规格、字段名数组、字符串五种形态）；每个字段都必须出现在 result.json 顶层。
- **原样回填**：契约里的模板值（含默认值）原样保留；缺失字段按类型给 `null`（array/list 型给 `[]`、object 型给 `{}`）；不改名、不删未知键。
- **冲突优先契约**：若契约字段与 `case_id/status/runtime` 等核心字段同名，核心字段先落值、契约字段视为已满足，并写入 `_contract.notes` 与 change_log，不静默覆盖。
- **`_contract`**：记录 `fields / shape / added / missing_filled / notes`，作为可复核的对照表。

本包统一字段（与契约字段并列）：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|ok",
  "primary_outputs": [{"path": "fig1.svg", "kind": "svg"},
                      {"path": "fig1.png", "kind": "png"}],
  "figures": [{"figure_id": "fig1", "source_ref": "/input/fig1.png"}],
  "asset_mapping": {"path": "asset_mapping.json", "schema": "asset-mapping/v1",
                    "assets": [], "stage_mapping": []},
  "style_config": {"path": "style_config.json", "schema": "style-config/v1"},
  "evidence_map": [{"id": "ev_1", "claim_kind": "object", "claim": "...",
                    "source_ref": "/input/fig1.png",
                    "locator": {"page": 1, "anchor": "node n1"}, "quote": "逐字原文",
                    "status": "confirmed", "basis": "vision", "maps_to": ["n1"]}],
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [],
  "change_log": [], "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

**change_log（本版强化点）**：每次改写 result.json 都追加一条 `{time, action, detail, target?, status_before?, status_after?}`，至少覆盖 `scaffold → contract_backfill → extract → generate → render → validate → finalize` 七类动作；数组为空必须在对应字段或 `uncertainty` 说明原因，不得静默省略。`status` 诚实：产物齐全且校验通过才可 `complete`。字段语义与图面语法见 `references/contract-spec.md`，交付清单见 `references/contract-checklist.md`。

## 4. 风格只定义一次，图稿各自引用

- **style_config.json（design tokens）**：单一事实来源，规定调色板、字体、线宽、箭头，以及每个 `object class` 的唯一画法/图标/配色。
- **asset_mapping.json**：登记案例给定素材（`asset_id` + locator/quote + 视觉说明），记录图稿→素材的 `stage_mapping`。
- **figure_spec.json**：每张图的对象、关系、标签、`counts`、`preserve`（内容不变量）与溯源 id；内容由此程序化展开。
- 生图提示词 = **逐字相同的风格块**（style_config 展开）+ **随图变化的内容块**（figure_spec 展开），素材一律引用 `asset_id`；`scripts/main.py prompts` 生成 `prompts.json` 并断言风格块全图一致。

新增/替换图稿时：只改该图 figure_spec 内容块，复用既有 style_config 与 asset_mapping，不整组重定义。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段，任何阶段不等收尾才写文件。**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + 目录 |
| 1 抽取登记 | 3–7 min | ≤20 | 实际材料 → evidence_map + figure_spec + style_config/asset_mapping 初版 |
| 2 生成导出 | 7–12 min | ≤20 | spec+tokens → 生图模型出图 → SVG+PNG → 自检 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用，均只依赖标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也先写 `status=partial/insufficient_evidence` 骨架；随后 `contract` 子命令回填契约。
2. **发现材料**：`python scripts/main.py inspect ...` 写 `/app/work/inventory.json`；`init` 落 style/asset/spec 模板。
3. **抽取登记**：读实际材料（图像用视觉/OCR），写 `/app/work/evidence_map.json`（locator + 逐字 quote）、`figure_spec.json`、`style_config.json`、`asset_mapping.json`，并把来源写回 result.json 的 sources/evidence_map。
4. **生成**：`python scripts/main.py prompts ...` 组合提示词调用生图模型出 PNG；`python scripts/main.py render --spec ... --style ... --out /app/output` 产出可编辑 SVG（改 spec 可重绘）。
5. **校验**：`python scripts/main.py validate --input /input --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py finalize ...` 逐条过 §6 清单，修复不一致，置 status。

## 6. 自检清单（逐条勾选，对应评分维度）

**指定对象与素材用对**
- [ ] 已读实际材料，未脑补对象名/数量/关系
- [ ] 指定对象全部入 spec，counts 与来源逐项相等
- [ ] 每个素材登记 asset_id + locator/quote，applies_to 覆盖要求图稿

**系列图风格统一**
- [ ] 每个 object class 只有一套画法/图标/配色
- [ ] 所有图共享同一 style_config，无单图私改（如需差异已写 change_log）
- [ ] 提示词风格块逐字相同，内容块仅随图变

**内容保留完整准确**
- [ ] 生成前后核对 preserve：对象/标签/方向/版式方向/数量不变
- [ ] 未新增/删除/改名材料不存在的对象、浓度、时间点、单位
- [ ] 关键结论/图元带 evidence_id，可指回 evidence_map

**图稿与配置符合交付**
- [ ] 实际出图（SVG+PNG），result.json 合法且含 case_id
- [ ] result.json 逐字段回填 output_contract，change_log 覆盖七类动作；status 诚实
- [ ] validate 退出码 0

**可靠复用**
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON 退出码 0 且记录 errors；重复运行稳定
- [ ] 改 spec 重跑 render 可重绘；替换图稿沿用既有配置

## 7. 证据溯源规范

- `evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文），缺任一者 validate 直接报错；渲染的 SVG 图元写 `data-object-id`/`data-evidence-id`。
- `status` 五态：`confirmed`、`inferred`（notes 写推理）、`pending_human`、`conflict`（两来源不一致都记录）、`not_reported`（显式负向核验「无浓度/无时间点」）。
- 图片来源标注 `basis=vision` 或 `basis=ocr`（OCR 需人工复核）；冲突不隐藏，不虚构引用、DOI、数值。

## 8. 降级与诚实标注

- 缺图文本层 → 用 OCR/视觉识读，sources 标「OCR/视觉识别，需人工复核」。
- 缺字体 → 用系统无衬线替代并记录替换；无法嵌入则 font_check="none" 并写 uncertainty。
- 生图失败 → 保留已产出 SVG，`primary_outputs` 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定对象不画或标「推测」，绝不编造对象名、浓度、时间点、单位。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；不伪造评测分数与运行结果。

## 9. 脚本与目录

- `scripts/main.py`：scaffold / inspect / init / contract / prompts / render / validate / finalize。
- `scripts/core_impl.py`：确定性实现（发现、契约回填、SVG 渲染、提示词、校验、合并）。
- `scripts/selftest.py`：交付前自检（空输入/坏 JSON/全链路），退出码 0 为通过。
- `references/contract-spec.md`、`references/contract-checklist.md`：契约与清单。

边界：一个 Skill 只解决「系列图一致性 + 契约对齐」一类任务；没有真实材料时输出 `insufficient_evidence` 与缺口。
