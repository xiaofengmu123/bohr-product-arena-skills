# 图面语法与 figure_spec.json 规范

本文件定义 `figure_spec.json` 的字段与渲染语义，使「改数据 → 重绘」可复现。渲染器只接受
本语法，遇到未知字段忽略、缺失字段用默认值，绝不猜测内容。

## 顶层结构

```json
{
  "meta": {"width": 1600, "height": 1000, "title": "...", "background": "#ffffff", "dpi": 300},
  "entities": [], "relations": [], "labels": [], "legend": []
}
```

- `meta.width/height`：SVG viewBox 尺寸（用户单位，1:1 视为像素）。
- `meta.dpi`：导出目标 DPI（PNG 物理尺寸与 PDF 页面尺寸据此换算）。
- 所有坐标 y 轴向下，原点在左上（画布约定）；渲染器内部对 PDF 做 y 翻转。

## entities（实体）

```json
{"id": "n1", "label": "Protein X", "x": 200, "y": 300, "w": 160, "h": 60,
 "kind": "entity", "fill": "#dbeafe", "stroke": "#1e40af", "rx": 8, "text_size": 18,
 "evidence_id": "ev_001", "source_ref": "paper.pdf"}
```

- `id` 必填且唯一，供 relations 引用。
- `label` 是图中可见文本，必须来自材料逐字片段或如实标注改写（写进 evidence notes）。
- `fill/stroke` 用十六进制；颜色与图例/数据表分类必须一致。
- `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`。

## relations（关系）

```json
{"id": "r1", "from": "n1", "to": "n2", "type": "activates", "label": "phosphorylates",
 "evidence_id": "ev_002", "source_ref": "paper.pdf"}
```

`type` 与箭头语义（渲染器内置，可被 `label` 覆盖文字）：

| type | 箭头 | 语义 |
|-|-|-|
| activates / upstream / causal / temporal / maps | 三角箭头 → | 激活/上游/因果/时序/映射 |
| inhibits / inhibition | 竖杠 ┤ | 抑制 |
| contains / binds / part_of | 无箭头 | 包含/结合/组成 |

- 方向不可倒置：`from`（源）→ `to`（靶）。抑制写 `inhibits` 不写 `activates`。
- 关系两端 `from`/`to` 必须指向 entities 中已存在的 `id`，否则渲染器写注释跳过。

## labels（自由标注）与 legend（图例）

- `labels`：`{"id","x","y","text","size","anchor","evidence_id","source_ref"}`，用于轴名、
  单位、子图编号（A/B/C）等。
- `legend`：`{"id","x","y","label","symbol","color","size","evidence_id","source_ref"}`。
  `symbol` 取 `arrow`（激活箭头）、`bar`（抑制竖杠）、`box`（色块）。图例必须与 entities 的
  分类/颜色**同源**：图例项颜色取自数据表分类值，而不是另写一份颜色。

## 分层

渲染器输出固定分层：`layer-background`、`layer-relations`、`layer-entities`、
`layer-labels`、`layer-legend`。每层是 `<g data-layer="...">`，元素级含 `data-id`、
`data-evidence-id`、`data-source-ref`，便于机器复核溯源与按层编辑。

## 导出参数换算

- PNG：`width_px = meta.width × scale`，`height_px = meta.height × scale`，`dpi = meta.dpi`
  （pHYs 写入，探针可读回）。
- PDF：页面物理尺寸 = `meta.width / dpi × 72` 点 × `meta.height / dpi × 72` 点；文本用
  可编辑矢量（外部渲染器嵌入字体；标准库回退用 Helvetica 非嵌入，如实标注）。
