# 图面语法与 figure_spec.json 规范

## 1. 目的

figure_spec.json 是「数据 → 图」的单一事实来源。渲染器只读 spec，不做任何科学判断；
改 spec 重跑 render 即重绘，且输出字节确定（确定性）。evidence_map.json 与之通过
`evidence_id` 双向互指。

## 2. spec 顶层结构

```json
{
  "case_id": "字符串（可空）",
  "canvas": {"width": 1600, "height": 1000, "dpi": 300, "background": "#ffffff"},
  "title": "图题（可选）",
  "subtitle": "副题（可选）",
  "panels": [ {"id": "p1", "label": "A", "title": "...", "bbox": [x,y,w,h],
               "nodes": [], "edges": [], "annotations": [], "legend": {}} ],
  "nodes": [], "edges": [], "annotations": [], "legend": {},
  "evidence_map": [ {"id": "ev_001", "source_ref": "paper.pdf", "quote": "..."} ]
}
```

- 无 `panels` 时用顶层 `nodes/edges/annotations/legend`；两者可共存，渲染器合并。
- `evidence_map` 在 spec 内嵌时只供渲染器解析 `data-source-ref` 与 `<title>`，完整证据
  以 `/app/work/evidence_map.json` 为准（两者必须同 id 同源）。

## 3. node（实体）

```json
{"id": "n1", "label": "EGFR", "kind": "protein",
 "x": 100, "y": 100, "w": 180, "h": 56, "rx": 8,
 "fill": "#E6F4EA", "stroke": "#188038", "font_size": 15,
 "evidence_id": "ev_001"}
```

- `x/y/w/h` 可省略：省略任意一个即触发全图确定性自动布局（分层最长路径，同层按 id 排序）。
- `kind` 决定默认配色，见下。显式 `fill/stroke` 优先于 kind 调色板。
- 标签过长自动折行（CJK 按字符、ASCII 按空格，最多 3 行）。

## 4. edge（关系）

```json
{"id": "e1", "from": "n1", "to": "n2", "kind": "activation",
 "stroke": "#5F6368", "stroke_width": 2.0, "evidence_id": "ev_003"}
```

`kind` 决定箭头语义（方向恒为 from→to，不得倒置）：

- 实线箭头：`activation/upstream/downstream/causal/temporal/promotes/induces/leads_to/increases`
- 实线＋末端横杠（抑制）：`inhibition/suppresses/represses/blocks/decreases`
- 虚线箭头（包含）：`containment/contains/includes/composed_of`
- 无箭头实线（并列/结合/映射/关联）：其余，如 `binding/interaction/mapping/parallel/association`

## 5. legend 与 annotation

- `legend.items`：`[{"label": "蛋白质", "kind": "protein", "evidence_id": "ev_004"}]`。
  图例 swatch 与 node 用同一 `kind` 调色板，保证「图例与实体同源」。
- `annotation`：`{"text": "...", "x": 40, "y": 660, "color": "#5F6368", "evidence_id": "ev_005"}`。

## 6. kind 调色板（固定，保证确定性）

entity(蓝)、protein(绿)、gene(红)、rna(黄)、complex(紫)、process(橙)、small_molecule(青)、
disease(粉)、cell_type(绿)、method(深紫)、data(灰)、default(浅灰)。
具体十六进制值以 `scripts/core.py` 的 `PALETTE` 为准。

## 7. 渲染产物与可编辑性

- SVG 按层分组：`layer-background / layer-title / layer-edges / layer-nodes /
  layer-legend / layer-annotations / layer-panel-labels`，每层是独立 `<g>`。
- 每个图元带 `data-entity-id / data-kind / data-evidence-id / data-source-ref`，
  并含 `<title>` 写入 evidence_id · source_ref · quote 片段（悬停可见）。
- 标签用 `<text>`/`<tspan>`，不转路径，可直接改字。

## 8. 证据地图（强化版 evidence_map）

每条证据：

```json
{"id": "ev_001", "claim_kind": "entity|relation|value|unit|legend|annotation",
 "claim": "人类可读的科学结论", "source_ref": "paper.pdf", "source_path": "/input/paper.pdf",
 "locator": {"page": 3, "section": "Results", "anchor": "para 2", "char_span": [1024, 1188]},
 "quote": "逐字原文", "quote_norm": "空白规范化的原文",
 "status": "confirmed|inferred|pending_human|conflict|not_reported",
 "basis": "text|ocr|table|figure|inference", "maps_to": ["n1"],
 "confidence": "high|medium|low", "contradictions": [], 
 "lineage": [{"version": "v1", "changed_by": "extract", "reason": ""}],
 "notes": ""}
```

硬约束：`id` 唯一；`quote` 逐字非空；`locator` 至少含 page/section/anchor/char_span 之一；
`maps_to` 指向图元 id；`status=conflict` 时 `contradictions` 记录另一条证据 id 与不一致点。
