# 图面语法与规范导出 / 文件检查（export-spec）

本文件规定 SVG 图面语法、导出预设、文件检查规则与降级策略。渲染器
`scripts/main.py render` 与本文件保持一致。

## 1. figure_spec.json 图面语法

```json
{
  "title": "图题",
  "type": "flow",              // flow | chart | structure
  "direction": "LR",           // LR | TB（自动布局方向）
  "width": 1600, "height": 1000,
  "entities": [
    {"id": "n1", "label": "实体名", "kind": "entity", "evidence_id": "ev_001",
     "source_ref": "notes.md", "color": "#4C72B0", "x": null, "y": null}
  ],
  "relations": [
    {"id": "r1", "from": "n1", "to": "n2", "kind": "activate",
     "evidence_id": "ev_003", "source_ref": "notes.md", "label": ""}
  ],
  "series": [{"label": "A", "value": 10, "color": "#4C72B0",
              "evidence_id": "ev_004", "source_ref": "data.csv"}],
  "legend": [{"label": "entity", "color": "#4C72B0", "symbol": "box"}],
  "captions": ["标注"], "notes": []
}
```

- `entities[].kind` 支持 `entity/protein/gene/process/condition/input/output/group/data`。
  形状映射：condition→菱形，input/output→平行四边形，group→虚线圆角框，
  data→圆柱，其余→圆角/直角矩形。
- `relations[].kind` 支持 `activate/upstream/downstream/causal/temporal`（实线箭头）、
  `inhibit/suppress`（T 形抑制符，红色）、`contains/part_of`（虚线）、
  `sibling/parallel`（点线）、`maps_to`（双箭头）。
- 未显式给 `x/y` 时，自动分层布局：以无入边的实体为 0 层做最长路径分层，
  LR 方向左→右、TB 方向顶→底，结果确定（同一 spec 两次渲染一致）。
- 图例与实体/系列**同源**：不改 `legend` 时，flow 图按实体 kind/颜色自动生成图例；
  chart 图按 `series` 生成图例。改数据后重跑 render 即可重绘。

## 2. 分层可编辑 SVG

渲染产物为 `<g id="layer-...">` 分层（background/title/edges/nodes/legend/captions），
文本保持为可编辑 `<text>`。每个图元带 `data-evidence-id` 与 `data-source-ref` 属性，
供 `scripts/main.py validate` 机器复核溯源。改标签无需整张重画。

## 3. 导出预设

| 产物 | 目标参数 |
|-|-|
| figure.svg | 分层、可编辑文本、UTF-8、含证据属性 |
| figure.png | 1600×1000、白底、目标 DPI≥150（向量源可上采样至 300）、RGB |
| figure.pdf | 矢量、`%PDF-` 头、字体尽量嵌入 |

导出器按 `rsvg-convert → inkscape → ImageMagick` 顺序探测（subprocess 调用）。
导出后真实解析文件头报告宽高/DPI/色彩空间/字体嵌入，而非写死参数。

## 4. 文件检查规则（本包侧重点）

`scripts/main.py inspect --file <path>` 与 `export` 后的 records 会给出：

- magic 字节（PNG `\x89PNG`、PDF `%PDF-`）是否合法
- PNG：IHDR 宽高、位深、color type（映射为 grayscale/RGB/indexed/RGBA）、pHYs DPI
- PDF：页数、`/Font` 计数、`/FontFile` 嵌入计数
- SVG：层数、`<text>` 数、`data-evidence-id` 数

## 5. 降级与诚实标注

- 缺 `pdftotext`：PDF 文本层不抽取，`extraction_report.json` 标 `no_text_layer`，
  sources 标「OCR/人工复核」。
- 缺渲染器：保留 SVG 源文件，`export_files` 记 `status=failed + reason`，
  result.json `status=partial`，不伪造 PNG/PDF。
- 材料缺失/矛盾：写 `uncertainty`，不确定实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不冒充完成，不伪造评测分数与运行结果。
