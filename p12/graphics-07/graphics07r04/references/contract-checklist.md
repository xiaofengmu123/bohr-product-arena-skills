# 输出契约与自检清单

本文件是 `result.json` 字段语义与交付前逐条勾选清单。运行时先读
`/input/case.json` 的 `output_contract`，**原样回填其全部键**（缺值给 `null`
或 `[]`，不改名、不删未知键），再增补本 Skill 的字段。

## 1. result.json 字段语义

| 字段 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 案例标识；缺失填 `unknown` |
| `status` | string | `complete` / `partial` / `failed`，必须与产物一致 |
| `primary_outputs` | array | 主产物路径，如 `[{"path":"figure.svg","kind":"svg"}]` |
| `editable_source_files` | array | 可编辑源文件；`layers`、`editable_text` 如实填写 |
| `export_files` | array | 导出件；PNG 记录 `format/width_px/height_px/dpi/color_space/font_check/tool/status` |
| `provenance` | array | 图元级溯源：`element/kind/evidence_id/source_ref/mapping/confirmed` |
| `evidence_map` | array | 证据条目：`id/claim_kind/claim/source_ref/locator/quote/status/basis/maps_to/notes` |
| `sources` | array | 来源文件：`ref/path/used_for` |
| `uncertainty` | array | 不确定性：`item/reason/impact/mitigation`，空时须说明原因 |
| `limitations` | array | 本版强化字段：每条 `item/level/detail`，`level` ∈ `confirmed|inferred|unknown|not_reported` |
| `pending_human` | array | 需人工确认项，空时说明原因 |
| `errors` / `degradations` | array | 错误与降级记录，不得静默省略 |
| `change_log` | array | `time/action/detail`，记录人工修改量与返工轮次 |
| `runtime` | object | `started_at`、`case_keys`（output_contract 键） |
| `output_contract_keys` | array | 记录本次契约键，供 `validate` 复核 |
| `degradation_level` | int | 0–4 降级阶梯（见 SKILL.md §6） |
| `degradation_note` | string | 当前阶梯文字说明 |

**evidence_map 硬约束**：每条必须同时含 `locator`（结构化定位）与 `quote`
（逐字原文）；`status` 五态：`confirmed` / `inferred` / `pending_human` /
`conflict` / `not_reported`。二者缺一，`validate` 报错。

## 2. 交付前逐条勾选（对应评分维度）

### 实际效果
- [ ] 走通「材料 → spec → SVG → 导出」，不是套模板插画
- [ ] 每个通道、面板、方向、层级与来源一致（DAPI≠GFP、A/B 编号不重、伪彩与通道对应）
- [ ] 图中不出现材料中不存在的通道名 / µm 长度 / 物镜倍率 / 像素尺寸
- [ ] 比例尺状态与证据一致：`confirmed` 才标 µm，否则只标 px 且注明 `µm unknown`
- [ ] 覆盖通道标记、面板编号、比例尺、图题、图例等必要图面元素
- [ ] `provenance` / `evidence_map` 每条都能定位到来源，可独立复核

### 使用增益
- [ ] 数据改动后能重绘（改 `figure_spec.json` 重跑 `render`）
- [ ] 输出可编辑 SVG：改标签/通道名不整张重画
- [ ] `change_log` 如实记录人工修改量与返工轮次

### 创新增益
- [ ] 图像→通道/比例尺抽取方法可说明（`extract` + `classify_scale`）
- [ ] 结构化字段驱动图例与比例尺重绘（legend/scale 与 panels 同源）
- [ ] 导出前合规检查（`validate`）真实运行

### 可靠体验
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性布局、固定随机种子）
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

### 生态贡献
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例/比例尺规范可复用
- [ ] 沉淀案例与经验，不预写正式答案

## 3. 校验命令

```bash
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
python -B scripts/selftest.py   # 离线自检，退出码 0 为通过
```
