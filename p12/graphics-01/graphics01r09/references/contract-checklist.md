# 契约与交付清单（contract / checklist）

本文件是 `SKILL.md` 的可执行核对表与字段语义说明；脚本 `scripts/main.py validate`
按同一规则做机器校验。人（或 Agent）交付前逐条过一遍。

## 1. result.json 统一字段

| 字段 | 类型 | 语义 |
|---|---|---|
| `case_id` | string | 来自 case.json，缺失填 `unknown` |
| `status` | string | `complete / partial / insufficient_evidence / failed / ok`，诚实填写 |
| `primary_outputs` | array | 主产物 `[{path, kind}]`，path 相对 `/app/output/` |
| `figures` | array | `[{figure_id, source_ref, outputs[]}]` |
| `asset_mapping` | object | 素材对应关系 + `schema`，含 `assets[]`、`stage_mapping[]` |
| `style_config` | object | 设计令牌 + `schema` |
| `evidence_map` | array | 每条含 `id/claim_kind/claim/source_ref/locator/quote/status/basis/maps_to` |
| `sources` | array | 材料与识别方式（视觉/OCR 需标注人工复核） |
| `uncertainty` | array | 所有不确定项、缺口、限制 |
| `pending_human` | array | 需人工确认项 |
| `errors` / `degradations` | array | 错误与降级记录 |
| `change_log` | array | `[{time, action, detail}]`，ISO8601 |
| `runtime` | object | `started_at`、`case_keys`、`phase` |

**契约回填**：case.json 的 `output_contract` 全部键必须原样出现在 result.json 中，
缺值给 `null` / `[]`，不改名、不删未知键。

## 2. evidence_map 硬规则

- 每条必须有 `locator`（结构化定位，如 `{"page":1,"anchor":"node n1"}`）与
  `quote`（逐字原文）；缺任一者 `validate` 报错。
- `status` 五态：`confirmed` / `inferred`（notes 写推理）/ `pending_human` /
  `conflict`（两来源不一致都记录）/ `not_reported`（显式负向核验）。
- 图片来源标 `basis=vision` 或 `basis=ocr`（OCR 需人工复核）。
- 渲染 SVG 的图元写 `data-object-id`、`data-evidence-id`，可指回 evidence_map。
- 冲突不隐藏；不虚构引用、DOI、数值。

## 3. 三份工作文件（单一事实来源）

- `style_config.json`（`style-config/v1`）：调色板、字体、线宽、箭头，以及每个
  `object class` 的唯一画法/图标/配色。**每个 class 只有一套画法**。
- `asset_mapping.json`（`asset-mapping/v1`）：`assets[]` 登记案例素材
  （`asset_id + locator/quote + 视觉说明 + applies_to`），`stage_mapping[]` 记录
  图稿→素材→对象 id 的对应关系。
- `figure_spec.json`（`figure-spec/v1`）：每张图的对象、标签、关系方向、版式方向、
  `counts`、`preserve`（内容不变量）、`evidence_id`。

生图提示词 = **逐字相同的风格块**（由 style_config 展开）+ **随图变化的内容块**
（由 figure_spec 展开），素材一律引用 `asset_id`。

## 4. 交付自检清单

**指定对象与素材用对**
- [ ] 已读实际材料，未凭文件名/领域标签脑补对象名、数量、关系、浓度、时间点、单位
- [ ] 指定对象全部入 figure_spec，`counts` 与来源逐项相等
- [ ] 每个素材登记 `asset_id + locator/quote`，`applies_to` 覆盖要求图稿

**系列图风格统一**
- [ ] 每个 object class 只有一套画法/图标/配色
- [ ] 所有图共享同一 style_config；如需差异已写 change_log
- [ ] 提示词风格块逐字相同，内容块仅随图变

**内容保留完整准确**
- [ ] 生成前后核对 `preserve`：对象/标签/方向/版式方向/数量不变
- [ ] 未新增/删除/改名材料不存在的对象、浓度、时间点、单位
- [ ] 关键结论/图元带 `evidence_id`，可指回 evidence_map

**图稿与配置符合交付**
- [ ] 实际出图（可编辑 SVG + PNG 预览），result.json 合法且含 case_id
- [ ] 回填 output_contract 全部字段；status 诚实
- [ ] `python -B scripts/main.py validate ...` 退出码 0

**可靠复用**
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON 退出码 0 且记录 errors；重复运行稳定
- [ ] 改 spec 重跑 render 可重绘；替换图稿沿用既有 style/asset 配置

## 5. 状态判定（finalize 自动推断，人工可改）

- 校验通过 + 有图 + 有 style → `complete`
- 无图且无证据 → `insufficient_evidence`
- 其余 → `partial`
