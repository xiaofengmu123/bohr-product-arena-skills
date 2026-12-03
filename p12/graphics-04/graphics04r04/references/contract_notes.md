# 契约与不确定性规范（graphics-04 · 文字修正与中英双语排版）

本文件是 `SKILL.md` 的字段级补充：讲清 result.json 各字段语义、证据溯源要求、
评分维度映射，以及本包的核心设计取舍——**降级与不确定性显式化**。

## 1. 输出契约（以 case.json 为准）

运行时先读 `/input/case.json` 的 `output_contract`，两种形态都兼容：

| 形态 | 示例 | 处理 |
|---|---|---|
| dict 五字段 | `{"case_id": ..., "status": ..., ...}` | 逐键原样回填 |
| list 七字段 | `["case_id", "status", "editable_source", ...]` | 逐项原样回填 |

缺值一律给 `null` / `[]` / `{}`，不改名、不删未知键；缺省时回退到 graphics 七字段
`case_id / status / editable_source / export_artifact / content_map / compliance_checks / exceptions`。

无论契约形态如何，信封字段**始终**补齐（空数组也不静默省略，缺什么写什么）：

- `sources`：输入材料索引（source_id + rel_path + kind + size）
- `uncertainty`：非 confirmed 的修正、OCR 需求、字体/渲染器缺失等不确定性
- `pending_human`：无法核实、需人工确认的条目
- `change_log`：每个阶段的动作与时间（init/extract/apply/export/finalize 各记一条）
- `errors` / `degradations`：脚本错误与降级事实
- `runtime`：skeleton_version、contract_keys、elapsed_ms、generated_at

`status` 四态：`ok`（零 FAIL 且确有修正落地）/ `partial`（有降级或缺口）/
`insufficient_evidence`（无工作稿）/ `input_error`（case.json 不可用）。

## 2. content_map 条目（文字修正溯源）

每条文字修正写一条，字段：

```json
{
  "id": "t1", "kind": "text_edit",
  "original": "原始文字（逐字）",
  "corrected_zh": "修正后中文", "corrected_en": "修正后英文",
  "error_kind": "spelling|terminology|formatting|unit|label|direction",
  "confidence": "confirmed|inferred|uncertain|not_verifiable",
  "locator": "S2:figure.svg#t1",
  "quote": "逐字原文",
  "evidence_id": "ev_t1", "layout_mode": "stack|inline"
}
```

硬约束：`locator` 与 `quote` **缺一不可**；`selfcheck` 会把缺证据的条目判 FAIL。

## 3. 证据溯源与置信度（本包侧重点）

| confidence | 含义 | 处置 |
|---|---|---|
| `confirmed` | 原文可逐字核对，修正有明确依据 | 正常应用 |
| `inferred` | 合理推断（如常见术语拼写） | 应用，但写入 uncertainty |
| `uncertain` | 依据不足或可能误判 | 应用并标待复核，写入 pending_human |
| `not_verifiable` | 无法核实（OCR 失败、字迹不清） | **保留原文，绝不猜**，写入 pending_human |

缺数据不编造：读不出文字就标 OCR 需求；术语译名没把握就标 `uncertain` 并保留原文，
**绝不**生成材料中不存在的基因名、浓度、时间点、单位或术语。

## 4. 评分维度映射

| 维度 | 分值 | 本包落点 |
|---|---|---|
| 实际效果 | 40 | 文字修正准确、双语完整、可编辑 SVG + 真实 PNG/PDF、逐条溯源 |
| 使用增益 | 25 | `edit_spec.json` 可复跑、术语表可复用、`apply` 一键重排 |
| 创新增益 | 15 | 文字修正模型 + 中英对齐 + 确定性校验 + 不确定性五态 |
| 可靠体验 | 10 | 兜底交付、异常降级、两次运行一致、缺工具如实标注 |
| 生态贡献 | 10 | 契约/排版规范/检查清单可复用、失败清单沉淀 |

## 5. 边界

- 不伪造文件、评测分数、运行记录；PNG/PDF 兜底必须写进 `exceptions`。
- 只做文字修正与双语排版，不重画整张图的图形结构（不新增/删除科学实体）。
- 改动后必须保留原 SVG 的图层与可编辑性，不把文字转成路径。
