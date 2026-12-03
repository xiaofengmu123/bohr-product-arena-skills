# 契约字段与 XRD 图面语法

本文件是 `result.json` 与 `figure_spec.json` 的字段语义说明，供 Agent 复核与
`validate` 命令使用。凡数组为空，必须在对应字段或 `uncertainty` 中说明原因，
不得静默省略。

## 1. result.json 字段语义

| 字段 | 必填 | 语义 |
|-|-|-|
| `case_id` | 是 | 来自 case.json 的 case_id/id/challenge_id；缺失填 `unknown` |
| `status` | 是 | `complete` / `partial` / `failed`，按实际产物诚实标注 |
| `primary_outputs` | 是 | 主产物清单，如 `[{"path":"figure.svg","kind":"svg"}]` |
| `editable_source_files` | 是 | 可编辑源文件，SVG 应标 `layers=true, editable_text=true` |
| `export_files` | 是 | 导出件，含 format/width_px/height_px/dpi/color_space/font_check/tool/note |
| `provenance` | 是 | 图元→证据映射，`element/kind/evidence_id/source_ref/mapping/confirmed` |
| `evidence_map` | 是 | 每条含 `id/claim/source_ref/locator/quote/status/basis/maps_to` |
| `sources` | 是 | 使用过的材料及其用途 |
| `uncertainty` | 是 | `item/reason/impact/mitigation` 四条完整 |
| `pending_human` | 是 | 需人工判定的事项 |
| `errors` / `degradations` | 是 | 运行错误与降级记录 |
| `change_log` | 是 | `time/action/detail`，如实记录人工修改与返工 |
| `runtime` | 是 | `started_at` 与 `case_keys` |

**关键约束**：result.json 必须**原样回填** case.json 的 `output_contract` 全部键；
缺值填 `null`/`[]`，不改名、不删未知键。evidence_map 每条缺 `locator` 或 `quote`
时，`validate` 直接报错。

## 2. evidence_map 的 status 五态

- `confirmed`：quote 直接支持 claim。
- `inferred`：合理推断，notes 写明推理依据。
- `pending_human`：需人工确认，列入 pending_human。
- `conflict`：两个来源不一致，都记录并标注。
- `not_reported`：材料未记载，用于显式负向核验（如「无卡片号」「无强度单位」）。

`basis` 取 `data`（数据表）/`text`（文字）/`ocr`（图像识别）/`figure`（图稿）。
`basis="ocr"` 时 sources 必须标「OCR 识别，需人工复核」。

## 3. figure_spec.json 图面语法

```json
{
  "title": "图题（可空）",
  "canvas": {"width": 1200, "height": 760, "background": "#ffffff"},
  "x_axis": {"label": "2θ (°)", "min": 10.0, "max": 80.0},
  "y_axis": {"label": "Intensity (a.u.)"},
  "patterns": [{"id": "p1", "label": "Sample A", "color": "#1f77b4",
                 "offset": 0, "linewidth": 1.6, "data": [[2θ, I], ...],
                 "evidence_id": "ev_000", "source_ref": "data.csv"}],
  "peaks": [{"id": "pk1", "pattern": "p1", "x": 26.6, "y": 850.0,
              "hkl": "(111)", "label": "(111)", "phase": "CeO2",
              "evidence_id": "ev_001", "source_ref": "data.csv"}],
  "legend": {"show": true, "items": [{"label": "Sample A", "color": "#1f77b4"}]},
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}]
}
```

规则：

- `x_axis.min/max` 缺省时由数据自动确定；量程必须覆盖全部峰并留边。
- `peaks[].y` 缺省时从匹配的 pattern 数据中按最近 2θ 反查，保证峰标与曲线一致。
- 图例若省略 `items`，由 patterns 的 label/color 同源生成，避免图例与曲线脱节。
- 每个 pattern/peak 可带 `evidence_id` 与 `source_ref`，渲染器写成 SVG 的
  `data-evidence-id` / `data-source-ref`，供机器复核。

## 4. XRD 自查要点

| 项目 | 检查内容 | 常见错误 |
|-|-|-|
| 横轴 | 2θ（°），量程含全部峰且留边 | 轴标反、缺单位、裁峰 |
| 纵轴 | 强度（a.u./counts） | 缺单位、量程不合理 |
| 峰位 | 标注 2θ 与数据峰逐一对应 | 凭空增峰、张冠李戴 |
| 晶面 | hkl 与物相/卡片号匹配 | 晶面标错、位置错位 |
| 物相 | 名称与材料/卡片一致 | 物相名编造、卡片号虚构 |
| 图例 | 颜色/线型/样品名与曲线一致 | 图例与曲线脱节、offset 未标 |

不确定的峰/晶面不画或标「推测」；材料未记载的峰位、晶面、物相、单位绝不编造。

## 5. 导出预设与降级

- 优先 `rsvg-convert` / `inkscape` / `convert` / `magick`（PDF 还试 `cairosvg`）。
- 全部不可用时，PNG 用纯 Python 栅格化（真实像素，文字以 SVG 为准），PDF 写最小
  矢量 PDF（ASCII 文本用 Helvetica，中文以 SVG 为准），并在 export_files 记
  `tool="python-stdlib"`。
- 任一导出失败：保留 SVG 源文件，export_files 记 `failed+reason`，status 降为
  `partial`，不伪造产物。
