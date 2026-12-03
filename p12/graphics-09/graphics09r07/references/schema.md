# 中间表示 Schema（v3.0.0）

本包采用「提取计划 → 图模型」两级中间表示，`figure_model.json` 是唯一事实源。
所有坐标必须成对出现（像素坐标 `pixel:[x,y]` 与数据坐标 `data:{x,y}`），
每个关键图元带 `evidence_id` 指回 `evidence_map.json`。

## plan.json（第一级：提取计划）

```json
{
  "schema_version": "3.0.0",
  "case_id": "challenge-xxx",
  "created_at": "ISO8601",
  "source_image": {"path": "figure.png", "width_px": 1200, "height_px": 900},
  "steps": [
    {"id": "calibrate-axes", "status": "todo|done", "note": "...", "evidence": []},
    {"id": "extract-curves", "status": "todo|done", "note": "...", "evidence": []},
    {"id": "map-legend", "status": "todo|done", "note": "...", "evidence": []}
  ],
  "curves": [],
  "axis_notes": "",
  "uncertainty": []
}
```

## figure_model.json（第二级：单一事实源）

```json
{
  "schema_version": "3.0.0",
  "case_id": "challenge-xxx",
  "source": {"image": "figure.png"},
  "canvas": {"width_px": 1200, "height_px": 900, "unit": "px"},
  "axes": {
    "x": {
      "label": "time", "unit": "s", "scale": "linear",
      "calibration": [
        {"data": 0.0, "pixel": [140, 812], "evidence_id": "ev_x_0"}
      ],
      "range": {"min": 0, "max": 10}
    },
    "y": { "...": "同上" }
  },
  "curves": [
    {
      "id": "c1", "label": "curve A", "source_ref": "figure.png",
      "color": "#1f77b4", "style": {"stroke": "#1f77b4", "width": 2},
      "points": [
        {
          "id": "c1-pt0", "pixel": [140, 812],
          "data": {"x": 0.0, "y": 0.02},
          "evidence_id": "ev_c1_001", "source_ref": "figure.png",
          "origin": "measured|derived"
        }
      ]
    }
  ],
  "legend": [{"curve_id": "c1", "label": "curve A", "evidence_id": "ev_legend_1"}],
  "uncertainty": []
}
```

约束：

- 每轴 `calibration` 至少 2 个锚点；锚点不足 `validate` 直接报 issue。
- 每条曲线 `points` 至少 2 个点；每点必须有 `pixel` 与 `data`。
- 不确定或无法核实的点标 `"origin": "derived"`，不得冒充实测读数。
- 图例 `label` 必须逐字抄录图中文本，禁止脑补名称、浓度、时间点、单位。

## evidence_map.json（证据映射）

```json
{
  "entries": [
    {
      "id": "ev_c1_001",
      "claim_kind": "point|axis|legend|text",
      "claim": "曲线在 x=0,y=0.02 处读值",
      "source_ref": "figure.png",
      "locator": {"pixel": [140, 812], "page": null},
      "quote": "图中该处曲线读值 x=0,y=0.02",
      "status": "confirmed|inferred|pending_human|conflict|not_reported",
      "basis": "image|text|derived",
      "maps_to": ["c1-pt0"]
    }
  ]
}
```

- `locator`（结构化定位）与 `quote`（逐字原文或像素读值描述）二者缺一，
  `validate` 直接报 issue。
- `status` 五态语义：
  - `confirmed`：图/表中直接可核对；
  - `inferred`：由材料推断（notes 必须写推理过程）；
  - `pending_human`：材料不足，待人工确认；
  - `conflict`：两个来源不一致，二者都记录；
  - `not_reported`：已显式核验为「材料未报告」。

## result.json（输出契约，回填）

`result.json` 必须同时包含：

1. 题目 `output_contract` 的全部键（缺值 `null`/`[]`，不改名、不删未知键）；
2. 本包标准字段：`case_id`、`status`、`primary_outputs`、
   `editable_source_files`、`export_files`、`data_files`、
   `intermediate_artifacts`、`provenance`、`evidence_map`、`sources`、
   `uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、
   `runtime`、`digitization`、`contract`。

`status` 取值：`complete | partial | failed | insufficient_evidence | input_error`。
