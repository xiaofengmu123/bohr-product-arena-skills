---
name: series-figure-unifier
description: 面向系列科研插图的素材复用与风格统一 Skill。从 /input/case.json、task.md 与参考图稿抽取对象清单、素材对应关系、配色/字体/图标规则及需保留的科学内容，生成可复用的 style_spec.json 与 asset_map，并据此调用生图模型逐张产出风格统一的系列图（PNG 预览，必要时可编辑 SVG），最终交付符合 output_contract 的 result.json。核心强化为证据溯源：每条对象定义、素材映射、样式规则与保留项均带 locator 与逐字 quote，evidence_map 采用细粒度 claim_kind 结构。适用于系列机制图/流程图/结构关系图的一致化与增补替换；不用于创造科学内容、统计数值绘图或海报美化。
version: 1.0.0
---

# 系列科研插图·素材复用与风格统一（series-figure-unifier）

## 1. 角色与适用场景

本 Skill 负责「案例材料 → 统一风格规范 → 系列图稿 → 复用配置」的完整链路。核心目标不是单张图的美观，而是让同一系列内对象画法、图标、配色、字体一致，新增或替换图稿时沿用已确认的素材映射与样式规则。

适用：多张相关科研插图的风格统一、既有图稿的按规范重绘、增补/替换单张图、资产与样式配置沉淀。
不适用：凭空创造科学内容、统计数值计算、海报封面版式、论文正文写作。

成功只看三点可检验标准：① 案例指定的对象、素材及数量在图稿中准确落实；② 同一系列的对象画法/图标/配色/字体一致；③ 原有科学内容与案例指定保留部分未被篡改，且资产映射与样式配置可复用。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：案例标识、任务说明、图稿与对象说明、可用素材、参考样式、`output_contract`、材料文件路径。
- `/input/task.md`：题目总体要求与评分维度。

材料（参考图、素材图、样式说明）由 case.json 指定路径，通常在 `/input/` 下。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

**先读实际文件内容，禁止仅凭文件名或领域标签脑补对象、数量、配色、字体或图稿内容。** 引用图稿中的视觉要素时先看图（read_image），不得猜测。case.json 的 `output_contract` 字段必须原样回填全部键。

## 3. 输出契约

必须产出 `/app/output/result.json`，其中：

- 必含 `case_id`（缺失填 `unknown`）与 `status`（`complete|partial|failed|insufficient_evidence|input_error`）。
- 原样回填 `output_contract` 的全部字段（未知键不改名、不删除，缺值填 `null`/`[]`）。
- 增补标准字段：`figures`、`asset_mapping`、`style_config`、`primary_outputs`、`sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、`evidence_map`、`change_log`、`runtime`。

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "partial",
  "figures": [{"id": "fig_1", "path": "figures/fig_1.png",
               "source_ref": "reference_1.png", "format": "png",
               "evidence_ids": ["ev_004"]}],
  "asset_mapping": [{"object_id": "o1", "object_label": "...",
                     "asset_ref": "asset_a.png", "used_in": ["fig_1"],
                     "evidence_id": "ev_002", "status": "confirmed"}],
  "style_config": {"path": "style_spec.json", "schema_version": "1.0.0",
                   "summary": {"palette": ["#...", "..."], "font": "..."}},
  "evidence_map": [{"id": "ev_001", "claim_kind": "object", "claim": "...",
                    "source_ref": "case.json", "basis": "text",
                    "locator": {"path": "objects[0]", "line": 12, "anchor": "..."},
                    "quote": "逐字原文", "status": "confirmed",
                    "maps_to": ["style_spec.objects.o1"], "conflict_with": [],
                    "notes": ""}],
  "sources": [{"ref": "case.json", "path": "/input/case.json",
               "used_for": "对象与素材对应"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [], "runtime": {"started_at": "ISO8601"}
}
```

主产物另写：`/app/output/style_spec.json`（可复用样式配置，含对象目录、素材映射、调色板、字体、图标与逐图构图规范）与 `/app/output/figures/`（逐张生成的图稿，PNG 为主，案例要求时附可编辑 SVG）。字段语义见 `references/style-spec.md` 与 `references/contract-checklist.md`。数组为空时必须在对应字段或 `uncertainty` 中说明原因。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段都不等收尾才写文件；**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进**。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial)+/app/work |
| 1 抽取建规范 | 3–7 min | ≤20 | 实际材料+参考图 → evidence_map.json+style_spec.json+asset_map |
| 2 逐图生成 | 7–12 min | ≤20 | style_spec.json+参考图 → figures/*.png(+svg) |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也要先写合法 partial/failed 骨架。
2. **抽取建规范**：`python -B scripts/main.py extract --input /input --work /app/work` 发现材料并抽取 case.json/task.md 文本；随后**实际看图**，形成对象清单、素材映射、样式规则与保留项，逐条写入 `/app/work/evidence_map.json` 与 `/app/work/style_spec.json`（每条 evidence 带 locator+逐字 quote）。
3. **组装生图提示词**：`python -B scripts/main.py prompt --spec /app/work/style_spec.json --out /app/work/prompts.json`，把样式 tokens 与逐图内容要求拼成统一 prompt；据此调用生图模型逐张生成，写 `/app/output/figures/`。
4. **合并与自检**：`python -B scripts/main.py merge --result /app/output/result.json --spec /app/work/style_spec.json --evidence /app/work/evidence_map.json --output-dir /app/output`；再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。逐条过 §6 清单，修复对象/配色/字体/保留项不一致，补 limits，置 status。

### 4.1 逐图生图协议（内容保留 + 风格统一）

- **已有图稿**：把原图作为参考底稿传给生图模型，prompt 同时注入 style_spec 的 `style` 规范与该图 `preserve` 列表，要求「在保持原图科学内容、节点数、方向与布局不变的前提下，仅统一画法/图标/配色/字体」。
- **新增/替换图稿**：不传参考底稿，按 style_spec 的 `objects`/`layout`/`preserve` 生成，沿用同一 palette/font/icon_style，复用已有 `objects` 与 `asset_mapping`。
- **生成后核对**：逐张回看生成图（read_image），对照 style_spec 的对象清单与 `preserve`；发现对象错配、方向倒置、节点数变化或配色/字体不一致即重生成，最多 2 轮，返工记录入 change_log。
- **交付格式**：PNG 预览必须；案例要求可编辑 SVG 而模型只出位图时，保留 style_spec.json 作为可编辑真源，如实注明「SVG 未生成，以 spec 重绘替代」。

## 5. 证据溯源与风格复用规范

- `evidence_map` 每条必须含 `locator`（结构化定位：JSON path/行号/锚点或图像区域）与 `quote`（文本逐字原文；图像来源给区域描述并标 `basis:"image"`），缺任一者 validate 直接报错。
- `claim_kind` 细分为：`object`（对象含义与数量）、`asset_mapping`（对象↔素材对应）、`style_rule`（配色/字体/图标/画法）、`content_preserve`（需保留的科学内容/方向/节点数）、`composition`（逐图构图与子图）、`constraint`（交付约束）。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、`pending_human`（需人工）、`conflict`（来源不一致，均记录于 conflict_with）、`not_reported`（材料未记载，用于显式负向核验）。
- `style_spec.json` 是唯一真源：对象目录、asset_map、palette、font、icon 与逐图构图同源引用，改 spec 后重跑 prompt/生成即可重绘；生成图不得使用 spec 之外的配色或图标。
- 冲突信息不隐藏；不虚构对象名、数量、配色值、字体名、DOI 或数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**指定对象与素材（对错）**
- [ ] 每个案例指定对象的科学含义、数量在图稿中逐一落实
- [ ] 每个对象↔素材对应与案例给定一致，无错配、漏配、多配
- [ ] 逐图使用的素材与 asset_mapping 一致

**风格统一（画法/配色/字体）**
- [ ] 同类对象画法、图标在全部图稿中一致
- [ ] palette 与字体在所有图稿中一致，且取自 style_spec
- [ ] 新增/替换图稿沿用已确认的素材映射与样式规则

**内容保留（完整准确）**
- [ ] 原有科学内容、方向、层级、节点数与布局方向未被篡改
- [ ] 案例指定保留部分逐项存在，不出现材料中不存在的对象/标签/数值

**交付要求**
- [ ] result.json 含 case_id 与 output_contract 全部字段
- [ ] 图稿文件、style_spec.json、asset_mapping 均实际生成且可打开
- [ ] evidence_map/provenance 每条可定位到来源，可独立复核
- [ ] change_log 如实记录人工修改与返工轮次

**可靠与诚实**
- [ ] 按本文件步骤可独立完成一次出图；重复运行稳定
- [ ] 缺数据/缺参考图/生图失败时如实标注，不编造

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺参考图 → 按 spec 文本规则生成，sources 标「无参考图，按文本规则生成」；不确定视觉细节写 uncertainty。
- 缺素材文件 → asset_mapping 记 `pending_human`，不伪造素材路径或内容。
- 生图模型失败 → 保留已生成图稿与 style_spec，figures 记 failed+reason，status=partial，不伪造 PNG/SVG。
- 材料缺失或矛盾 → 写 uncertainty；不确定的对象不画或标「推测」，绝不编造对象名/数量/配色/字体/数值。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录用相对路径调用，全部只用 Python 标准库：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py extract --input /input --work /app/work`
- `python -B scripts/main.py prompt --spec <spec.json> --out <prompts.json>`
- `python -B scripts/main.py merge --result <result.json> --spec <spec.json> --evidence <evidence.json> --output-dir <dir>`
- `python -B scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python -B scripts/selftest.py`

详见 `references/contract-checklist.md` 与 `references/style-spec.md`。
