# result.json 字段定义与状态口径

本文件是 `SKILL.md` 输出契约的字段级规范。Agent 填字段时逐项对齐，确保同一案例两次运行结果一致。

## 1. 顶层信封（每个案例必填）

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 原样保留 case.json 中的 case_id，缺失时给空字符串 |
| `status` | string | `ok \| partial \| insufficient_evidence \| input_error`，见 §5 |
| `<output_contract 字段>` | 任意 | case.json `output_contract` 全部键原样回填，缺值给 `null` 或 `[]` |
| `figures` | array | 结构化图表数组（主产物），见 §2 |
| `tables` | array | 结构化表格数组，见 §3 |
| `sources` | array | 证据溯源，每项 `{locator, quote, page?, type?}` |
| `uncertainty` | object | `{not_reported:[], conflicts:[], low_confidence:[]}` |
| `pending_human` | array | 需人工接管的位置 `{item, why}` |
| `change_log` | array | `{time, action, detail}`，每次落盘追加 |
| `errors` / `degradations` / `limitations` | array | 运行错误 / 降级 / 图本身限制 |
| `runtime` | object | `{started_at, finished_at, duration_s, script, version}` |

## 2. `figures[]` 单图对象（读得准 / 提得全 / 交得出）

```json
{
  "figure_id": "Fig.1A", "panel": "a", "chart_type": "scatter",
  "chart_type_status": "direct_read",
  "axes": [ { "axis": "x", "scale": "linear", "scale_status": "direct_read",
              "label": "Time", "unit": "s", "unit_prefix": {"symbol":"m","factor":1e-3},
              "tick_start": 0, "tick_interval": 1, "tick_interval_status": "direct_read",
              "range": {"min":0,"max":10,"status":"direct_read"},
              "ticks": [{"pixel":120,"value":0,"label":"0"}], "dual_axis": false } ],
  "series": [ { "series_id":"s1","name":"Control",
                "legend": {"color":"#000","marker":"circle","line_style":"solid"},
                "points":[{"x":1.0,"y":2.3,"x_err":null,"y_err":0.4}],
                "point_count":12, "point_count_status":"estimated",
                "trend":"monotonic increase","trend_status":"inferred"} ],
  "error_bars": [{"series_id":"s1","direction":"y","type":"sd",
                  "type_status":"direct_read","value":0.4}],
  "significance_markers": [{"between":["A","B"],"symbol":"*","ns":false,
                            "p_level":"<0.05","p_level_status":"direct_read"}],
  "peaks": [{"x":2.1,"y":8.9,"label":"2.1","intensity_unit":"a.u."}],
  "scale_bar": {"length":10,"unit":"um","pixel_length":200,"pixels_per_unit":20},
  "caption": "逐字图注", "caption_locator": "p3",
  "missing_elements": [], "notes": []
}
```

字段约定：
- `chart_type` 取值：`line | scatter | bar | box | spectrum | image | heatmap | unknown`。
- `scale` 取值：`linear | log10 | log2 | unknown`；双轴图用 `dual_axis=true` 且 axes 含 `x`、`x2`/`y2` 两条。
- 单位量级必须显式：`unit_prefix` 记录前缀符号与倍率，禁止静默换算（mV 不等于 V）。
- `*_status` 后缀为证据分级（见 §4）；数值与单位都带 status。
- `points` 每点可带 `x_err`/`y_err`（误差线数值），缺省给 `null` 不编造。
- `significance_markers.p_level_status` 区分图内符号直接可读与按图注/方法推断。

## 3. `tables[]` 单表对象

```json
{ "table_id": "Table 1", "caption": "逐字表题", "locator": "p4",
  "header": ["Group","n","Mean","SD"],
  "rows": [{"cells":["Ctrl","10","2.3","0.4"]}],
  "row_count": 1, "col_count": 4, "notes": [] }
```

原表优先用 pdf-text-tool 文字层；扫描件/图片表经 pdf-render-tool + ocr-tool，`notes` 标 `source=ocr`。

## 4. 证据分级（四态，字段后缀统一）

| 值 | 含义 | 使用场景 |
|---|---|---|
| `direct_read` | 图中/OCR/文字层直接可见 | 刻度数字、轴标签、图例、显著性符号 |
| `inferred` | 有依据的合理推断 | 趋势、按图注/方法推断的误差线类型 |
| `not_reported` | 材料未给出 | 缺单位、缺图例、缺像素图注 |
| `extraction_failed` | 本应可读但读取失败 | 过曝、裁剪、重叠、OCR 失败 |

规则：
- 未报告内容不编造，写 `not_reported` 并把缺口记入 `uncertainty.not_reported`。
- 冲突信息两项都记录并标 `source_conflict`，不静默择一。
- 题面“输入修订 v2”规定：未提供像素的其他图注只在 `not_reported` 列缺口，不构造。

## 5. status 口径

| status | 触发条件 |
|---|---|
| `ok` | 全部 output_contract 字段已按证据填齐，无阻断性缺口 |
| `partial` | 已产出部分结果，存在可解释缺口（limitations 非空） |
| `insufficient_evidence` | 缺原图/原表或材料不足以作答 |
| `input_error` | case.json 缺失、坏 JSON、输入不可解析 |

## 6. 最小调用示例（示意，非正式案例）

输入 `/input`：`case.json`（`case_id`、`output_contract`）、`task.md`、`fig.png`。调用：

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
python3 -B scripts/chartparse.py calibrate --anchors '[[10,0],[110,1]]' --scale linear
python3 -B scripts/main.py --verify --input /input/case.json --output /app/output/result.json
```

示意输出（标明为示例，不代表正式案例结果）：`result.json` 含 `case_id`、`status=partial`、`figures:[]`、`tables:[]` 与完整信封字段。
