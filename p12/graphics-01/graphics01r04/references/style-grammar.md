# 图面语法与 schema（style-grammar）

本文定义 style_config / asset_mapping / figure_spec / evidence_map 的字段语义与渲染约定。脚本 `scripts/core.py` 按本规范确定性渲染 SVG。

## 1. style_config（style-config/v1）

风格令牌是**单一事实来源**：同一系列的所有图稿共享同一份，任何单图视觉差异必须在 `change_log` 说明理由。

| 字段 | 含义 |
|-|-|
| `palette` | 色板：`primary/secondary/accent/positive/negative/neutral/surface/edge/text` 等语义色 → hex。语义色命名避免与具体对象绑定 |
| `typography` | `family`（字体族，允许 fallback 列表）、`label_size`、`title_size`、`weight` |
| `stroke` | `width`（图形描边）、`edge_width`（连线） |
| `arrow` | `head_size`、`fill`；连线方向由 `kind: arrow/directed` 决定 |
| `object_classes` | `class → {shape, fill, stroke, text_fill, rx}`；`shape ∈ {circle, ellipse, rect, roundrect, pill, hexagon, diamond}` |
| `canvas` | 默认画布宽高、背景、边距 |
| `shared_prompt_block` | 由 extract 阶段回填的风格块文本；未确认前不得宣称已统一 |

规则：每个 `object class` **只能有一套**画法/图标/配色；颜色必须引用 `palette` 的语义键（或直接 hex），不允许同名 class 在不同图稿中使用不同视觉。

## 2. asset_mapping（asset-mapping/v1）

| 字段 | 含义 |
|-|-|
| `assets[]` | 每条登记案例给定素材：`asset_id`（唯一）、`source_ref`（材料路径）、`locator`（结构化定位）、`quote`（逐字原文）、`basis`（vision/ocr）、`visual_desc`（视觉说明）、`applies_to`（适用图稿 id） |
| `stage_mapping[]` | `figure_id → {asset_ids[], evidence_ids[]}`，记录每张图稿实际用到的素材与证据 |

复用约定：新增/替换图稿时在 `stage_mapping` 追加条目并引用既有 `asset_id`，不重定义素材视觉。

## 3. figure_spec（figure-spec/v1）

| 字段 | 含义 |
|-|-|
| `figures[]` | 每张图一张规格 |
| `figure_id` | 图稿 id，等于产物文件名（不含扩展名） |
| `source_ref` | 对应原始图稿/材料路径 |
| `objects[]` | `id, class, label, x, y, radius/width/height, evidence_id`；可选 `inferred=true` 表示推测对象 |
| `relationships[]` | `id, from, to, kind(arrow/directed/undirected), evidence_id` |
| `labels[]` | `text, x, y, anchor, evidence_id` |
| `counts` | `class → 数量`；渲染与校验都要求与实际 objects 数量**逐项相等** |
| `preserve` | 内容不变量：`nodes`（对象数）、`orientation`（版式方向）、`labels`、`direction`（关系方向）、`units` 等 |

## 4. evidence_map（证据账本）

每条必须含 `id`、`claim_kind`、`claim`、`source_ref`、`locator`、`quote`、`status`、`basis`、`maps_to`。

- `status` 五态：`confirmed`（材料明确）、`inferred`（需在 `notes` 写推理链）、`pending_human`（需人工复核）、`conflict`（两来源不一致，都记录）、`not_reported`（显式负向核验：材料**未**给出某浓度/时间点/单位）。
- `locator` 为结构化定位（如 `{"page":1,"anchor":"n1"}` 或 `{"file":"notes.md","line":3}`）；`quote` 为材料逐字原文。除 `not_reported` 外二者缺一，validate 直接报错。
- 渲染 SVG 时把 `evidence_id` 写入图元的 `data-evidence-id`，`object id` 写入 `data-object-id`，实现图元→证据可回溯。

## 5. 生图提示词组合

- **风格块**：由 style_config 展开，系列内**逐字相同**，`scripts/main.py prompt` 输出后可逐字比对。
- **内容块**：由每张 figure_spec 展开，仅随图变化。
- 素材一律以 `asset_id` 引用，不把素材像素描述抄进内容块。

## 6. 诚实门（honesty gate）

`scripts/core.py` 的 `grounding_check` 强制：对象/关系引用的 `evidence_id` 必须存在于 evidence_map；`counts` 与实际对象数一致；`preserve.nodes` 与实际对象数一致。未标 `inferred` 且无证据的对象会产生警告；校验错误会阻止 `status=complete`。
