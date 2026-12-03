# 中间表示规范（plan.json / figure_model.json）

本文件定义两级中间表示的字段语义。渲染、导出、校验只消费这两个文件，
因此「模型 → 图稿 → 导出件 → 检查结论」可逐项对账；改数据或改导出要求后，
重跑 render/export 即可重绘，无需改动渲染器代码。

## 1. plan.json（导出计划）

由 `case.json` + `task.md` + `output_contract` 派生，声明「要做什么、按什么参数导出」。

| 字段 | 类型 | 语义 |
|-|-|-|
| `schema_version` | string | 固定 `"1.0"` |
| `case_id` | string | 来自 case.json 的 `case_id`/`caseId`/`id`；缺失填 `unknown` |
| `title` | string | 图标题，取自 case.title 或 task.md 首个标题；不得臆造 |
| `figure_kind` | string | `mechanism`/`flowchart`/`datachart`/`structure`/`concept`/`unknown`，由题面关键词推断 |
| `output_contract` | object | case.json 中的契约，**原样保存**，供 result.json 回填 |
| `required_files` | list | 必须产出的文件名，如 `["figure.svg","figure.png","figure.pdf"]` |
| `export_spec` | object | `{"formats":["svg","png","pdf"],"png":{"dpi":300,"width_px":...}}`；缺失用默认 |
| `materials` | list | 发现的材料 `{path, rel}` |
| `warnings` | list | 输入发现问题（缺 case.json、缺 task.md 等） |
| `budget` | object | `{total_seconds:900, max_requests:64, scaffold_by_seconds:180}` |
| `decisions` / `unknowns` | list | 已做决策与待定项，供人工复核 |

改导出要求（加 EPS、改 dpi、改物理尺寸）只改 `export_spec`，重跑 export 即生效。

## 2. figure_model.json（结构化图模型）

图内容的中立表示，与最终格式无关；SVG、PDF、PNG 三个渲染器都从它取数。

```json
{
  "schema_version": "1.0",
  "model_id": "<case_id+时间戳的 sha1 前12位>",
  "case_id": "demo-case-001",
  "figure_kind": "mechanism",
  "canvas": {"width": 1600, "height": 1000, "bg": "#ffffff", "dpi": 300},
  "title": {"text": "...", "evidence_id": "ev_t"},
  "layers": [
    {"id": "background", "name": "背景", "z": 0, "visible": true},
    {"id": "edges",     "name": "关系", "z": 1, "visible": true},
    {"id": "nodes",     "name": "实体", "z": 2, "visible": true},
    {"id": "annotations","name": "标注", "z": 3, "visible": true},
    {"id": "legend",    "name": "图例", "z": 4, "visible": true}
  ],
  "elements": [ ... ],
  "legend": {"x": 60, "y": 900, "items": [{"label":"激活","symbol":"line","color":"#b3452c","evidence_id":"ev_3"}]},
  "evidence_map": [ ... ],
  "revision": 2,
  "notes": []
}
```

### 2.1 图元（elements）

每个图元必须带 `id`（全局唯一）与 `layer`；有证据来源时带 `evidence_id` 与
`source_ref`，渲染器写成 SVG 的 `data-evidence-id` / `data-source-ref` 属性。

| kind | 必需字段 | 可选字段 | 说明 |
|-|-|-|-|
| `node` | id, x, y, w, h, label | style{fill,stroke,rx,font_size,text_fill} | 圆角矩形实体节点 |
| `edge` | id, from, to | label, style{stroke,stroke_width,arrow,dash} | 有向关系，端点指向节点中心 |
| `text` | id, x, y, label | style{font_size,fill,anchor} | 自由标注 |
| `rect` | id, x, y, w, h | style{fill,stroke} | 矩形/图例色块 |
| `line` | id, x1, y1, x2, y2 | style{stroke,stroke_width} | 坐标轴等直线 |
| `table` | id, x, y, rows, col_width, row_height | — | 数据表栅格，rows 为二维数组 |

`edge` 的方向语义由 `from`→`to` 决定；「激活/抑制」只体现在 `label` 与线条样式
（抑制建议 `dash`），**不得用箭头方向反置来表示抑制**。

### 2.2 evidence_map

每条证据必须含 `locator`（结构化定位：page/section/anchor）与 `quote`（逐字原文），
缺任一者 `validate` 报错。`status` 五态：

- `confirmed`：quote 支持 claim；
- `inferred`：合理推断，notes 写推理；
- `pending_human`：需人工；
- `conflict`：两来源不一致，都记录；
- `not_reported`：材料未记载（用于显式负向核验「无浓度/无时间点」）。

`maps_to` 指向 `elements[].id`，实现图元 ↔ 证据机器互指。

### 2.3 确定性约定

- 布局全部由 `x/y/w/h` 显式给出，无随机数、无自动布局漂移；
- 颜色取 `PALETTE` 默认值或模型显式覆盖，重复渲染字节级一致；
- `revision` 每次人工修改递增，写入 provenance 的 `version`，与 change_log 对应。

## 3. 可复核链路

```text
case.json + task.md ──scaffold──▶ plan.json + figure_model.json(骨架) + result.json(partial)
材料 ──extract──▶ materials_text.json（locator 索引与摘要）
figure_model.json ──render──▶ figure.svg（分层、data-evidence-id 可机器复核）
figure_model.json ──export──▶ figure.png / figure.pdf + export_records.json
merge：plan + figure_model + export_records → result.json（回填契约）
validate：result.json + 产物 ↔ 模型对账（退出码 0 通过 / 1 有 error）
```
