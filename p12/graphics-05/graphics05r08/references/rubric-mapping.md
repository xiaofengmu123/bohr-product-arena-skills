# 评分维度对齐与字段语义（rubric-mapping）

本文件是本包的核心设计说明：把题目五个评分维度**逐条映射到工作流阶段、自检项与
result.json 证据字段**，并使该映射成为可执行、可验证的机器规则。唯一真源是
`scripts/core.py::RUBRIC`；`scaffold` 把它写入 `result.json.rubric` 与
`/app/work/rubric.json`，`validate`/`merge` 对它做 coverage 检查并写
`rubric_coverage`。

## 1. 五维度 → 阶段 → 证据字段映射

| 维度（权重） | check_id | 流程阶段 | 证据字段/产物 | 判定 |
|-|-|-|-|-|
| 实际效果（40） | EF-01 | P1-P2 | evidence_map+findings+figure.svg+export ok（chain_full） | machine |
| 实际效果（40） | EF-02 | P1 | findings（非空且无 error） | machine |
| 实际效果（40） | EF-03 | P2 | evidence_map（语义一致性载体） | human |
| 实际效果（40） | EF-04 | P1 | limitations（不编造机制） | human |
| 实际效果（40） | EF-05 | P2 | figure.svg 含 data-evidence-id | machine |
| 实际效果（40） | EF-06 | P1 | evidence_map 每条含 locator+quote | machine |
| 使用增益（25） | RE-01 | P2 | figure.svg 存在 | machine |
| 使用增益（25） | RE-02 | P2 | figure_model.series_count>0（数据驱动） | machine |
| 使用增益（25） | RE-03 | P3 | change_log 含 action=merge | machine |
| 创新增益（15） | IN-01 | P0/P3 | rubric 完整（5 维度） | machine |
| 创新增益（15） | IN-02 | P2 | figure_model series_count>0 且 legend_items>0（同源） | machine |
| 创新增益（15） | IN-03 | P3 | runtime.validation.ran=true | machine |
| 可靠体验（10） | RL-01 | P0 | change_log 含 action=scaffold（早落盘门禁） | machine |
| 可靠体验（10） | RL-02 | P0-P3 | runtime.determinism 存在 | machine |
| 可靠体验（10） | RL-03 | P3 | export ok 或 failed 均带 reason（诚实降级） | machine |
| 生态贡献（10） | EC-01 | P1 | sources 非空 | machine |
| 生态贡献（10） | EC-02 | P0-P3 | change_log ≥2 步 | machine |
| 生态贡献（10） | EC-03 | P3 | rubric 自含且完整（5 维度） | machine |

## 2. machine 与 human 的边界

- `verify=machine`：脚本能确定性判定的**结构/格式/存在性**（字段是否齐全、证据是否带
  locator+quote、SVG 是否含回指属性、导出是否诚实记录）。coverage 用 `covered` 标记。
- `verify=human`：语义正确性（「图与来源一致」「不编造」）机器无法直接判定，只核对
  **证据载体已产出**（evidence_map/limitations 字段存在），coverage 仍标 `covered` 表示
  载体就绪，但语义结论由评审按 `human_question` 复核。**不得把语义项伪装成机器已核。**

## 3. rubric_coverage 语义

`rubric_coverage` 是五维度的覆盖报告，每个维度含 `covered/total/ratio` 与逐条
`criteria[]`（check_id、title、verify、covered、detail）。`validate` 对
`verify=machine` 且 `covered=false` 的项产生 warning，对契约缺失、证据缺 locator/quote、
必需产物缺失产生 error。`selftest.py` 在合成案例上断言 18/18 全覆盖，验证映射本身可执行。

## 4. result.json 字段语义

| 字段 | 语义 | 空时要求 |
|-|-|-|
| `case_id` | 案例标识，缺失填 `unknown` | 必填非空 |
| `status` | complete/partial/failed/insufficient_evidence/input_error/ok | 必填 |
| `primary_outputs` / `editable_source_files` | 主产物 / 可编辑源文件 | 空数组说明原因 |
| `export_files` | 导出件（path/format/status/tool/dpi/width_px/height_px/font_check/reason） | 失败记 failed+reason |
| `sources` | 输入来源（ref/path/locator/used_for） | 空数组说明原因 |
| `uncertainty` / `limitations` | 不确定项 / 显式局限 | 空数组说明原因 |
| `pending_human` / `errors` / `degradations` | 待人工 / 错误 / 降级 | 空数组说明原因 |
| `change_log` | time/action/detail，记录人工修改量与返工轮次 | 至少含 scaffold |
| `provenance` / `evidence_map` / `findings` / `fixes` | 溯源 / 证据 / 检查 / 修复 | 空数组说明原因 |
| `plan` / `figure_model` | 中间表示指针（path/schema + 汇总计数） | 可缺省 |
| `rubric` / `rubric_coverage` | 评分维度真源副本 / 覆盖报告 | 必填 |
| `contract` / `output_contract_filled` | output_contract 原样副本 / 回填值 | 可缺省 |
| `runtime` | started_at/case_keys/determinism/validation | 必填 |

`status` 判定：`figure.svg` 缺失 → `failed`；有 SVG 但缺 evidence/findings/export 任一 →
`partial`；三者齐备且 export 有 ok 项 → `complete`。

## 5. figure_model.json（图元模型）

```json
{
  "schema": "xrd-figure-model/1.0",
  "canvas": {"width_px": 1600, "height_px": 1000, "dpi": 300},
  "axes": {
    "x": {"label": "2θ (°)", "unit": "degree", "min": 10, "max": 80, "tick_step": null},
    "y": {"label": "Intensity (a.u.)", "unit": "a.u.", "max": null}
  },
  "series": [{"id": "s1", "label": "sample", "color": "#1f77b4", "line_width": 1.4,
              "data_ref": "sample.xy", "points": [[20.0, 120.0]], "data_source": "xy_table",
              "evidence_id": "ev_001"}],
  "reference_ticks": [{"id": "r1", "phase": "TiO2 rutile", "pdf": "JCPDS 21-1276",
                       "positions": [27.45], "style": "tick", "color": "#555555"}],
  "peaks": [{"id": "p1", "two_theta": 27.45, "hkl": "(110)", "phase": "TiO2 rutile",
             "intensity": 1000, "evidence_id": "ev_002"}],
  "legend": {"show": true, "items": [{"label": "sample", "color": "#1f77b4"}]},
  "title": "", "caption": "", "notes": []
}
```

渲染器只消费该模型，改模型重跑 `render` 即重绘；legend 与 series 由同一模型生成
（IN-02 的证据）。`series[].points` 保留原始数据（可重绘）；图片-only 案例
`data_source="image_only"`、`points=[]`。

## 6. evidence_map.json（证据溯源）

每条证据：`id/claim_kind/claim/source_ref/locator/quote/status/basis/maps_to/notes`。
硬性要求：关键结论/数值/图元必须有 `locator` 与逐字 `quote`，缺一 validate 报错。
`status` 五态：`confirmed/inferred/pending_human/conflict/not_reported`。
