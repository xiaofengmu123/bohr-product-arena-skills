# result.json 输出契约

`main.py` 的 init 阶段就落盘一份含全部字段的合法 partial 结果，后续阶段只做增量填充。
若 `/input/case.json` 自带 `output_contract`，则**以其全部键为准**、原样回填（缺值给
`null`/`[]`，不改名、不删未知键），再补齐下列规范三字段与通用字段。

## 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 输入标识；取 `case.json` 的 `case_id`/`id`/`armiId`/`challenge_id`，否则从 `task.md` 的 `challenge_id` 提取，再否则 `unknown_case` |
| `status` | string | `ok \| partial \| insufficient_evidence \| input_error \| failed`，取最诚实的程度；后续阶段只升级（更严重）不冲淡 |
| `presentation` | object | 主产物：可编辑演示文件及其页计划（见下） |
| `evidence_map` | object | 页级证据映射（schema v2，见下） |
| `render_record` | object | 渲染与版本记录（见下） |
| `sources` | list | 输入来源清单，每项 `{rel,path,kind,size_bytes?}`，供他人复跑 |
| `uncertainty` | list | 不确定项，每项 `{code,page?,detail}`；缺版式/字体/图源等写这里 |
| `pending_human` | list | 需人工补齐项，每项 `{code,detail}`；证据未定位写这里 |
| `errors` | list | 运行错误，每项 `{code,detail}` |
| `degradations` | list | 降级记录，每项 `{code,detail}` |
| `change_log` | list | 变更记录，每项 `{at,phase,detail,status?}`；幂等去重 |
| `runtime` | object | 运行元信息：`started_at/finished_at/elapsed_s/phase_order/budget/checkpoints/input_inventory` |

`runtime.budget` 是本 Skill 的核心记录：`total_time_s=900`、`total_requests=64`、
`plan_time_s/plan_requests` 为阶段计划合计，`phases[]` 为逐阶段 `{phase,time_s,requests,goal}`，
收口时回填 `elapsed_s/remaining_time_s`。`runtime.checkpoints[]` 记录每次落盘的墙钟时刻
`{at,elapsed_s,phase,status}`，证明“任意时刻被中断都留有可复核中间产物”。

## presentation

- `pptx_path`：可打开、可继续编辑的 `.pptx` 绝对路径
- `pdf_path`：真实渲染的 PDF 预览；`png_paths[]`：逐页 PNG 预览
- `slide_count`：幻灯页数（与 `render_record.integrity.slide_count` 一致）
- `page_plan[]`：每页 `{index,title,claim,layout,notes,refs}`；`notes` 为讲稿/备注，`refs` 为图/表/章节引用

## evidence_map（schema v2）

```json
{
  "schema": "evidence-map/v2",
  "pages": [
    {
      "page_index": 1, "page_title": "...",
      "claims": [
        {
          "claim_id": "p1c1", "claim": "结论句", "type": "result|method|finding|limit|...",
          "status": "verified|claimed|pending_human|source_conflict",
          "evidence": [
            {
              "locator": {"source": "materials/paper.txt", "line_start": 3, "line_end": 3},
              "quote": "材料原文的逐字片段",
              "verbatim": true,
              "confidence": "high|medium|low",
              "matcher": "exact|fuzzy|provided",
              "score": 1.0
            }
          ]
        }
      ]
    }
  ]
}
```

规则：`quote` 只取材料原文；`verbatim=true` 表示逐字一致。定位失败写
`pending_human` 且 `quote` 留空，**绝不编造**。多来源数值冲突同时保留两个来源并标
`source_conflict`。

## render_record

- `source_files[]`：源材料清单；`template_file`：所用模板路径
- `layouts_used[]`：实际套用的版式名；版式缺失时显式记录“用最接近版式 X 替代 Y”
- `fonts[]`：主题字体与回退字体；字体缺失时记录回退，不假装存在
- `exports[]`：导出件清单 `{rel,path}`
- `integrity`：`pptx_structure_check` 的输出，含 `slide_layout_map` 证明母版/版式继承关系真实发生
- `media[]`：图表清单 `{ref,path,kind}`；`checks[]`：确定性校验结果 `{scope,ok,detail}`

## work 目录约定（中间产物，可复跑）

- `work/input_inventory.json`：init 阶段输入清点（`case_json/task_md/template/materials`）
- `work/extracted/*.txt`：论文文本提取缓存（**只提取一次**，后续阶段只读缓存）
- `work/page_plan.json`：页计划（schema 见下），evidence/build 阶段的唯一依据
- `work/state.json`：各阶段完成状态与时间戳（幂等合并用）

## page_plan.json schema（work 中间产物）

```json
{
  "pages": [
    {
      "index": 1,
      "title": "研究方法",
      "claim": "一句话主张",
      "layout": "Title and Content",
      "notes": "讲稿/备注",
      "refs": ["fig:1", "sec:3.1"],
      "text_boxes": [
        {"text": "正文文本", "chars_per_line": 30, "box_lines": 6, "min_font_pt": 12}
      ],
      "claims": [
        {
          "claim_id": "p1c1", "claim": "结论句", "type": "method", "status": "verified",
          "source": "materials/paper.txt",
          "evidence": [
            {
              "locator": {"source": "materials/paper.txt"},
              "quote": "材料原文的逐字片段",
              "verbatim": true, "confidence": "high", "matcher": "manual", "score": 1.0
            }
          ]
        }
      ]
    }
  ]
}
```

`text_boxes[]` 供 validate 阶段的溢出启发式使用；`claims[].evidence[].quote` 由
evidence 阶段与 `work/extracted` 文本核对生成 locator。
