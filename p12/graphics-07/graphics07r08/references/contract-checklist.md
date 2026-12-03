# 输出契约与图面规范

运行时先读 `/input/case.json` 的 `output_contract`，**原样回填其全部键**
（缺值给 `null` 或 `[]`，不改名、不删未知键），再增补本 Skill 字段。
`figure_spec.json` 与 `result.json` 的 `provenance` / `evidence_map` 同源，
`id` / `evidence_id` 一一对应，供机器复核「图元 ↔ 证据 ↔ 来源」互指。

## 1. result.json 字段语义

| 字段 | 说明 |
|-|-|
| `case_id` | 案例标识；缺失填 `unknown` |
| `status` | `complete` / `partial` / `failed`，必须与产物一致 |
| `primary_outputs` | 主产物路径，如 `[{"path":"figure.svg","kind":"svg"}]` |
| `editable_source_files` | 可编辑源文件；`layers`、`editable_text` 如实填写 |
| `export_files` | 导出件；PNG 记录 `format/width_px/height_px/dpi/color_space/font_check/tool/status`，失败须带 `reason` |
| `provenance` | 图元级溯源：`element/kind/evidence_id/source_ref/mapping/confirmed` |
| `evidence_map` | 证据条目：`id/claim_kind/claim/source_ref/locator/quote/status/basis/maps_to/notes` |
| `sources` | 来源文件：`ref/path/used_for` |
| `uncertainty` | `item/reason/impact/mitigation`，空时须说明原因 |
| `limitations` | 每条 `item/level/detail`，`level` ∈ `confirmed|inferred|unknown|not_reported` |
| `pending_human` | 需人工确认项 |
| `errors` / `degradations` | 错误与降级记录，不得静默省略 |
| `change_log` | `time/action/detail`，记录动作与返工轮次 |
| `runtime` | `started_at`、`case_keys` |
| `output_contract_keys` | 本次契约键，供 `validate` 复核 |
| `dimension_map` | 五维评分定义（静态） |
| `selfcheck` | `scorecard` 的逐项检查结果（运行时真实计算） |

**evidence_map 硬约束**：每条必须同时含 `locator` 与 `quote`；`status` 五态：
`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`。
缺 `locator` 或 `quote`，`validate` 报错。

## 2. figure_spec.json 结构

```json
{
  "title": "Figure 1",
  "layout": {"rows": 2, "cols": 3, "panel_w_px": 512, "panel_h_px": 512,
             "gap": 12, "margin": 40},
  "panels": [
    {"id": "p1", "label": "A", "channel": "DAPI", "color": "#0000FF",
     "caption": "nuclei", "evidence_id": "ev_p1",
     "image": {"path": "img1.png", "width_px": 512, "height_px": 512},
     "scale_bar": {"known": true, "confidence": "confirmed",
                   "um_per_px": 0.1625, "evidence_id": "ev_scale"}}
  ],
  "legend": [{"label": "DAPI", "color": "#0000FF"}],
  "evidence_map": []
}
```

## 3. 比例尺标定规则（科学铁律）

物理长度（µm）只能来自可追溯证据，按置信度排序：

| 置信度 | 来源 | 允许标注 |
|-|-|-|
| `confirmed` | 显式 µm/pixel；或「物镜倍率 + 相机像素尺寸」换算 | 可标 `10 µm` 等物理长度 |
| `inferred` | 仅图像 DPI 换算 `25400/dpi` | 标物理长度，但须写 limitations（DPI 非采集标定） |
| `unknown` | 无任何依据 | 只标 `N px (µm unknown)`，严禁编造 µm |

`classify_scale()` 执行上述判断；任何面板未记载通道/伪彩时标 `unknown` 并写
`uncertainty`，不得脑补 DAPI/GFP/mCherry。

## 4. 图面元素与分层

SVG 按 `<g id="layer-...">` 分层：`layer-background`、`layer-title`、逐面板
`<g id="panel-...">`、`layer-legend`。图元带 `data-evidence-id` /
`data-panel-id` / `data-scale-status` / `data-image-path`。

1. 通道标记：面板左上角色块 + 通道名，颜色与 `panel.color` 一致；
2. 面板编号：A/B/C…（左下角），与材料给定分组一致；
3. 比例尺：右下角白底黑边横条 + 长度标签，`data-scale-status` 为
   `calibrated`（confirmed/inferred）或 `unknown`；
4. 图题：`title` 非空时置于顶部；
5. 图例：`legend` 非空时置于底部，与 panels 同源。

## 5. 校验命令

```bash
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
python -B scripts/main.py scorecard --result /app/output/result.json --out /app/output --work /app/work
python -B scripts/selftest.py   # 离线自检，退出码 0 为通过
```
