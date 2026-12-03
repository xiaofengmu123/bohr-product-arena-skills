# result.json 输出契约字段说明

所有路径均为运行时绝对路径；缺值用 `null`/`[]`，不删除未知键。`case.json` 自带 `output_contract` 时以其键为准，本规范字段作为补齐与扩展。

## 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 来自 `case.json` 的 `case_id`/`id`/`armiId`，否则取 `task.md` 的 `challenge_id`，再无则 `unknown_case` |
| `status` | string | `ok / partial / insufficient_evidence / input_error / failed`，必须诚实 |
| `sources` | list | 输入文件清单，每项 `{rel,path,kind,size_bytes}`；kind ∈ `data/markdown/paper/template/figure/material` |
| `uncertainty` | list | 未满足/存疑项 `{code,page?,detail}` |
| `pending_human` | list | 需人工确认项（证据未定位、语义存疑等） |
| `errors` | list | 可恢复错误 `{code,detail}` |
| `degradations` | list | 降级处置记录 `{code,detail}` |
| `runtime` | object | `{started_at,finished_at,phase_order[]}` |
| `change_log` | list | `{at,phase,detail,status?}`，幂等去重 |

## presentation

| 字段 | 类型 | 说明 |
|---|---|---|
| `pptx_path` | string|null | 可编辑演示文件路径；无法生成时为 `null` 并说明 |
| `pdf_path` | string|null | 渲染 PDF 预览 |
| `png_paths` | list | 逐页 PNG 预览路径 |
| `slide_count` | int|null | 页数 |
| `page_plan` | list | 每页 `{index,title,claim,layout,notes,refs}` |

## evidence_map（schema `evidence-map/v2`）

```json
{"schema":"evidence-map/v2","pages":[
  {"page_index":1,"page_title":"...","claims":[
    {"claim_id":"c1","claim":"...","type":"finding|method|result|limit","status":"supported|partial|pending_human",
     "evidence":[
       {"locator":{"source":"material","page":3,"line_start":12,"line_end":14},
        "quote":"材料原文逐字片段","verbatim":true,
        "confidence":"high|medium|pending_human","matcher":"exact|normalized","score":1.0}
     ]}
  ]}
]}
```

- `quote` 只取材料原文；未定位则 `pending_human` 且 `quote` 留空。
- 多来源数值冲突标 `source_conflict` 并保留两个来源。

## render_record

| 字段 | 类型 | 说明 |
|---|---|---|
| `source_files` | list | 源文件路径 |
| `template_file` | string|null | 模板路径 |
| `layouts_used` | list | `{index,layout,requested,fallback}`，记录版式选择与回退 |
| `fonts` | list | 使用字体及回退关系 |
| `exports` | list | 导出件 `{path,kind,ok}` |
| `integrity` | object|null | pptx 结构检查结果：`inheritance_ok / slide_count / slide_layout_map[]` 等 |
| `media` | list | 图片/溢出启发式等媒体记录 |
| `checks` | list | `{scope,ok,detail}` 逐项检查结论 |

## rubric_map（schema `rubric-map/v1`，本版新增）

```json
{"schema":"rubric-map/v1","dimensions":[
  {"key":"effect","name":"实际效果","score":40,"focus":"..."}
],"deliverables":[
  {"item":"presentation.pptx（模板真实套用）","dims":["effect"],"check":"render_record.integrity"}
]}
```

五个维度：`effect/gain/innovation/reliability/ecosystem`，与 `references/checklist.md` 及 `SKILL.md` 第 5/6 节一一对应。
