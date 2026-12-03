---
name: series-figure-style-engine
description: 为系列科研插图建立可复用的素材对应关系（asset_mapping）与风格令牌（style_config），据此调用生图模型统一产出/替换系列图稿，保证对象画法、图标、配色与字体一致，同时原样保留各图科学内容、关系方向、版式方向与对象数量；输出可编辑 SVG、PNG 预览、asset_mapping、style_config 与满足 case.json output_contract 的 result.json。内置确定性管线（scaffold/inspect/render/validate/finalize）与 selftest，同一输入两次运行产物一致。适用于多图一致性编排与增量替换，不用于数值计算、文献综述或单张海报美化。
version: 3.0.0
---

# 系列科研图素材与风格统一（series-figure-style-engine）

## 1. 角色与何时使用

把「一组图稿 + 可用素材 + 参考样式」沉淀为一套可复用风格系统：素材登记一次、风格令牌定义一次，每张图只写自己的内容块，再调用生图模型统一出图；新增/替换图稿时继续沿用已确认的 asset_mapping 与 style_config，不整组重定义。

判定成功不看美观，只看四类可检验标准：① 案例指定对象、素材及数量准确落实；② 全系列画法、图标、配色、字体一致；③ 原科学内容、关系方向、版式方向、对象数量完整保留；④ 实际交付图稿 + 可复用配置 + 满足 output_contract 的 result.json。**不自行创造科学内容**，不把「顶刊风格/去 AI 味」当作目标。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料（图稿、对象说明、可用素材、参考图、样式要求）由 `case.json` 指定路径，通常在 `/input/` 下。**先读实际文件内容再抽取**：对象名、数量、关系、方向、浓度、时间点、单位一律以材料原文为准，禁止凭文件名或学科标签脑补。图像材料用视觉识读（vision）或 OCR 读取并标注 `basis`；PDF 无文本层时用 OCR 并标注。工作目录 `/app/work/`，产物写 `/app/output/`。

## 3. 输出契约

必须产出 `/app/output/result.json`，**原样回填** `case.json` 的 `output_contract` 全部字段（缺值给 `null`/`[]`，不改名、不删未知键），另含本包统一字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|ok|input_error",
  "primary_outputs": [{"path": "fig1.svg", "kind": "svg"},
                      {"path": "fig1.png", "kind": "png"}],
  "figures": [{"figure_id": "fig1", "source_ref": "/input/fig1.png",
               "svg": "fig1.svg", "png": "fig1.png"}],
  "asset_mapping": {"path": "asset_mapping.json", "schema": "asset-mapping/v1",
                    "assets": [], "stage_mapping": []},
  "style_config": {"path": "style_config.json", "schema": "style-config/v1"},
  "evidence_map": [{"id": "ev_1", "claim_kind": "object", "claim": "...",
                    "source_ref": "/input/fig1.png",
                    "locator": {"page": 1, "anchor": "node n1"}, "quote": "逐字原文",
                    "status": "confirmed", "basis": "vision", "maps_to": ["n1"]}],
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面语法见 `references/style-grammar.md`，交付清单见 `references/contract-checklist.md`。数组为空必须在对应字段或 `uncertainty` 说明原因，不得静默省略。`status` 诚实：产物齐全且 `validate` 无错才可 `complete`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；**前 3 分钟内必须先用 `scaffold` 落盘一版 result.json（status=partial），之后只做增量改进**，任何阶段不等收尾才写文件。

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤6 | case.json+task.md → result.json(partial) + 目录 |
| 1 抽取登记 | 3–8 min | ≤20 | 实际材料 → evidence_map + figure_spec + style/asset 初版 |
| 2 生成导出 | 8–12 min | ≤22 | spec+tokens → 生图模型出 PNG → SVG 重绘 → 自检 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json |

具体步骤（脚本从 Skill 根目录用相对路径调用，均只依赖标准库）：

1. **落骨架**：`python3 scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也要先写 `partial`/`insufficient_evidence` 骨架，退出码恒为 0。
2. **发现材料**：`python3 scripts/main.py inspect` 写 `/app/work/inventory.json`；再 `python3 scripts/main.py init` 落 style/asset 模板。
3. **抽取登记**：读实际材料（图像用 vision/OCR），写 `/app/work/evidence_map.json`（每条含 locator + 逐字 quote）、`/app/work/figure_spec.json`、`/app/work/style_config.json`、`/app/work/asset_mapping.json`，并把来源写回 result.json 的 `sources`/`evidence_map`。
4. **生成**：先 `python3 scripts/main.py render --spec /app/work/figure_spec.json --style /app/work/style_config.json --out /app/output` 产出与 spec 一致的确定性可编辑 SVG（内容/方向基准，改 spec 可重绘，不依赖生图模型的不确定性）；再按 §6「风格块逐字相同 + 内容块随图变」组合提示词调用生图模型产出各图 PNG 预览（只负责视觉一致，不增删内容）。
5. **校验**：`python3 scripts/main.py validate --input /input --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python3 scripts/main.py finalize --input /input --result ... --evidence ... --assets ... --style ... --spec ...`，逐条过 `references/contract-checklist.md`，修复不一致后置 status；全部通过才 `complete`。

## 5. 自检清单（逐条勾选，对应评分维度）

**指定对象与素材用对**
- [ ] 已读实际材料，未脑补对象名/数量/关系/浓度/时间点/单位
- [ ] 指定对象全部入 `figure_spec`，`counts` 与来源逐项相等
- [ ] 每个素材登记 `asset_id` + locator/quote，`stage_mapping.applies_to` 覆盖要求图稿

**系列图风格统一**
- [ ] 每个 `object class` 只有一套画法/图标/配色（仅定义于 `style_config.object_classes`）
- [ ] 所有图共享同一 `style_config`，无单图私改（如确需差异已写 `change_log`）
- [ ] 生图提示词风格块逐字相同，内容块仅随图变；素材一律引用 `asset_id`

**内容保留完整准确**
- [ ] 生成前后核对 `figure_spec.preserve`：对象/标签/方向/版式方向/数量不变
- [ ] 未新增/删除/改名材料中不存在的对象、浓度、时间点、单位
- [ ] 关键结论/图元带 `evidence_id`，可指回 `evidence_map`

**图稿与配置符合交付**
- [ ] 实际出图（SVG+PNG），result.json 合法且含 `case_id`
- [ ] 回填 `output_contract` 全部字段；`status` 诚实
- [ ] `validate` 退出码 0

**可靠复用与确定性（10 分档）**
- [ ] `python3 -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON/坏编码退出码 0 且记录 errors；重复运行稳定
- [ ] 同一 spec+style 两次 `render` 产物字节一致（`fingerprint` 仅排除 runtime/change_log 时间戳）
- [ ] 改 spec 重跑 `render` 可重绘；替换图稿沿用既有 style/asset 配置

## 6. 生图提示词组合规则

- **风格块（逐字相同）**：由 `style_config` 展开的 palette、font、line、arrow 与每个 `object class` 的画法/图标/配色；全系列复用，禁止单图改写。
- **内容块（随图变）**：由 `figure_spec` 展开的对象清单（id + 数量）、关系方向、标签与 `preserve` 不变量；数值、浓度、时间点、单位只允许逐字取自材料。
- 素材引用 `asset_id` 而非重新描述；先渲染确定性 SVG 作内容/方向基准，生图 PNG 只负责视觉一致，不承担内容增删。

## 7. 证据溯源与确定性规范

- `evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文），缺任一者 `validate` 直接报错；渲染 SVG 图元写 `data-object-id`/`data-evidence-id`。
- `status` 六态：`confirmed`、`inferred`（notes 写推理）、`pending_human`、`conflict`（两来源不一致都记录）、`not_reported`（显式负向核验）、`input_error`。
- 图片来源标 `basis=vision` 或 `basis=ocr`（OCR 需人工复核）；冲突不隐藏，不虚构引用、DOI、数值。
- 确定性：JSON 按排序键序列化、SVG 坐标由 spec 固定、材料发现按文件名排序；`scripts/selftest.py` 用 `fingerprint` 验证同输入两次产物一致。

## 8. 降级与诚实标注

- 缺图文本层 → 用 OCR/视觉识读，`sources` 标「OCR/视觉识别，需人工复核」。
- 缺字体 → 用系统无衬线替代并记录替换；无法嵌入则 `font_check="none"` 并写 `uncertainty`。
- 生图失败 → 保留已产出确定性 SVG，`primary_outputs` 记 failed+reason，`status=partial`，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定对象不画或标「推测」，绝不编造对象名、浓度、时间点、单位。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不在 result.json 冒充完成；不伪造评测分数与运行结果。

## 9. 脚本与目录

- `scripts/main.py`：scaffold / inspect / init / render / validate / finalize / version。
- `scripts/core.py`：确定性实现（发现、契约回填、SVG 渲染、校验、合并、指纹）。
- `scripts/selftest.py`：交付前自检（空输入/坏 JSON/坏编码/确定性/全链路），退出码 0 为通过。
- `references/style-grammar.md`、`references/contract-checklist.md`：规则与清单。

边界：一个 Skill 只解决「系列图一致性」一类任务；没有真实材料时输出 `insufficient_evidence` 与缺口清单，不生成示例填充。
