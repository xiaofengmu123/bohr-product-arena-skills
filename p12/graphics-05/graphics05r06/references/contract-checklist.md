# 契约与中间产物字段语义

本文件规定 `result.json`、`figure_model.json`、`evidence_map.json` 的字段语义，
供 Agent 补写与 `scripts/main.py validate/merge` 核验。命名以英文为准，值用 UTF-8。

## 1. result.json（最终产物，必须产出）

| 字段 | 类型 | 语义 |
|-|-|-|
| `case_id` | str | 案例标识；缺失填 `unknown` |
| `status` | str | `complete` / `partial` / `failed`，按实际交付物诚实判定 |
| `primary_outputs` | list | 主产物：`{"path": "figure.svg", "kind": "svg"}` |
| `editable_source_files` | list | 可编辑源文件：`path/kind/layers/editable_text/note` |
| `export_files` | list | 导出件：`path/format/width_px/height_px/dpi/color_space/font_check/tool/status/note` |
| `sources` | list | 用到的材料：`ref/path/locator/used_for` |
| `uncertainty` | list | 不确定项：`item/reason/impact/mitigation` |
| `pending_human` | list | 需人工裁决项 |
| `errors` / `degradations` | list | 错误 / 降级记录 |
| `change_log` | list | `time/action/detail`，记录人工修改量与返工轮次 |
| `plan` | obj | `path/schema`，指向 plan.json |
| `figure_model` | obj | `path/schema`，指向 figure_model.json |
| `findings` / `fixes` | list | 缺陷清单 / 修复清单 |
| `evidence_map` | list | 证据映射，见 §3 |
| `runtime` | obj | `started_at/case_keys` |
| `output_contract_filled` | obj | 题目 `output_contract` 的**原样回填**（键名不改、缺值 `null`/`[]`） |

`status` 规则：所有必填字段齐备、无未修复 error 级缺陷 → `complete`；有降级或
`pending_human` → `partial`；主产物无法生成 → `failed`。

## 2. figure_model.json（图元模型，中间表示）

```json
{
  "schema": "xrd-figure-model/1.0",
  "case_id": "…",
  "canvas": {"width_px": 1600, "height_px": 1000, "dpi": 300},
  "axes": {
    "x": {"label": "2θ (°)", "unit": "degree", "min": 10, "max": 80, "tick_step": 10},
    "y": {"label": "Intensity (a.u.)", "unit": "a.u.", "max": null}
  },
  "series": [
    {"id": "s1", "label": "sample", "color": "#1f77b4", "line_width": 1.2,
     "data_ref": "sample.xy", "points": [[20.0, 120.0], ["…"]],
     "data_source": "xy_table|image_only", "evidence_id": "ev_001"}
  ],
  "reference_ticks": [
    {"id": "r1", "phase": "TiO2 rutile", "pdf": "JCPDS 21-1276",
     "positions": [27.45, 36.09], "style": "tick", "color": "#555555"}
  ],
  "peaks": [
    {"id": "p1", "two_theta": 27.45, "hkl": "(110)", "phase": "TiO2 rutile",
     "intensity": 1000, "evidence_id": "ev_002"}
  ],
  "legend": {"show": true, "items": [{"label": "sample", "color": "#1f77b4"}]},
  "title": "", "caption": "", "notes": []
}
```

语义要点：

- `series[].points` 为 `[[x, y], …]`，改数据后重跑 `render` 即重绘；仅图片时
  `data_source="image_only"`、`points=[]`，`uncertainty` 需说明数值不可重算。
- `axes.x.label` 必须含 `2θ`，`axes.y.label` 必须含强度量；错误由 X-01/X-02 捕获。
- `peaks[].two_theta` 必须在 x 轴范围内且为峰顶位置；`reference_ticks[].style`
  只能为 `tick`。

## 3. evidence_map.json（证据溯源）

每条证据：

```json
{
  "id": "ev_001", "claim_kind": "entity|relation|value|label|unit",
  "claim": "峰 2θ=27.45 对应 TiO2 (110)",
  "source_ref": "sample.xy", "locator": {"file": "sample.xy", "line": 3, "anchor": "第 3 行"},
  "quote": "27.45 1000",
  "status": "confirmed|inferred|pending_human|conflict|not_reported",
  "basis": "text|image|ocr",
  "maps_to": ["p1"], "notes": ""
}
```

硬性要求：每条关键结论/数值/图元都必须有 `locator` 与逐字 `quote`，缺一不可。
`basis="ocr"` 时在 `sources` 标注「OCR 识别，需人工复核」；两来源矛盾时两条都记录
并标 `conflict`；材料未记载时用 `not_reported` 显式负向核验。
