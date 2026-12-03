# 荧光显微组图与比例尺图面规范

本规范定义 `figure_spec.json` 的结构、比例尺标定规则与图面元素，供 `render`
与人工复核共用。目标：任何通道、面板、比例尺都能指回证据，且缺数据时显式降级。

## 1. figure_spec.json 结构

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
                   "um_per_px": 0.1625, "bar_px": 61.5,
                   "evidence_id": "ev_scale", "source_ref": "case.json"}}
  ],
  "legend": [{"label": "DAPI", "color": "#0000FF"}],
  "evidence_map": []
}
```

字段命名与 `result.json` 的 `provenance`/`evidence_map` 同源：`id`、`evidence_id`
必须能一一对应，便于机器复核「图元 ↔ 证据」互指。

## 2. 比例尺标定规则（核心科学约束）

物理长度（µm）只能来自可追溯证据，按置信度排序：

| 置信度 | 来源 | 允许标注 |
|-|-|-|
| `confirmed` | 显式 µm/pixel；或「物镜倍率 + 相机像素尺寸」换算 | 可标 `10 µm` 等物理长度 |
| `inferred` | 由图像 DPI 换算 `25400/dpi` | 标物理长度，但必须在 `limitations` 注明 DPI 非采集标定 |
| `unknown` | 无任何依据 | 只标 `N px (µm unknown)`，**严禁编造 µm** |

`classify_scale()` 自动执行上述判断：给定 `um_per_px` 判为 `confirmed`；仅给
`dpi` 判为 `inferred`；两者皆无判为 `unknown`。任何面板若材料未记载通道/伪彩，
通道标 `unknown` 并写入 `uncertainty`，不得脑补 DAPI/GFP/mCherry。

## 3. 图面元素清单

1. **通道标记**：面板左上角色块 + 通道名，颜色与 `panel.color` 一致；
2. **面板编号**：A/B/C…（左上角或左下角），编号与题目/材料给定的分组一致；
3. **比例尺**：面板右下角白底黑边横条 + 长度标签，状态属性 `data-scale-status`
   为 `calibrated` 或 `unknown`；
4. **图题**：`title` 非空时置于图版顶部；
5. **图例**：`legend` 非空时置于图版底部，与 panels 同源（改一处即重绘）；
6. **溯源属性**：图元带 `data-evidence-id` / `data-panel-id` / `data-image-path`，
   便于机器复核「图元 ↔ 证据 ↔ 来源」互指。

## 4. 分层结构

SVG 按 `<g id="layer-...">` 分层：`layer-background`、`layer-title`、`layer-legend`
与逐面板 `<g id="panel-...">`。分层保证「改标签不整张重画」：文本与色块各自成组，
重绘仅需改 `figure_spec.json` 后重跑 `render`。

## 5. 降级与不确定性（本版侧重点）

- 缺 `um_per_px` → 比例尺退化为像素标尺，`data-scale-status="unknown"`，写
  `uncertainty` 与 `limitations`，不写 µm。
- 缺通道名 → 面板通道标 `unknown`，写 `uncertainty`，不脑补荧光通道。
- 缺图像 → 面板绘制显式占位文本 `image not embedded`，保留可编辑结构，写
  `degradations`。
- 缺渲染器 → 保留 `figure.svg`，`export_files` 记 `status=failed` + `reason`，
  `status=partial`，不伪造 PNG/PDF。
- 材料矛盾 → 两来源都记录，`evidence_map` 标 `conflict`，不隐藏、不取巧。
