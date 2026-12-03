# 输出契约与评分维度对照清单

本文件说明 `result.json` 字段语义与自检勾选点，供交付前逐条核对。

## 1. 字段语义

| 字段 | 类型 | 语义 |
|-|-|-|
| `case_id` | string | 案例标识，缺失填 `unknown` |
| `status` | string | `complete` / `partial` / `failed`，诚实反映完成度 |
| `primary_outputs` | array | 主产物（通常 `figure.svg`） |
| `editable_source_files` | array | 可编辑源文件，含 `layers`、`editable_text` |
| `export_files` | array | PNG/PDF 导出件，含尺寸/DPI/色彩空间/字体检查/工具 |
| `provenance` | array | 图元 → 证据映射，`element`/`evidence_id`/`source_ref` |
| `evidence_map` | array | 逐条证据，必须含 `locator` + 逐字 `quote` |
| `sources` | array | 来源清单，含 `path`/`locator`/`used_for` |
| `uncertainty` | array | 不确定项：`item`/`reason`/`impact`/`mitigation` |
| `pending_human` | array | 需人工裁决项 |
| `errors` | array | 已捕获错误 |
| `degradations` | array | 降级处理记录（跳过超大文件、OCR、缺工具等） |
| `file_checks` | array | 产物检查结果：`check`/`expected`/`actual`/`passed` |
| `change_log` | array | 时间序修改记录 |
| `runtime` | object | `started_at`、`case_keys`、`output_contract_fields` |

题目 `output_contract` 字段必须原样回填：缺值给 `null`/`[]`，不改名、不删未知键。
`output_contract` 缺失或不可解析时回退上表基线字段集，并在 `uncertainty` 说明。

## 2. 图面语法（figure_spec.json）

```json
{
  "title": "图题",
  "width": 1600, "height": 1000,
  "palette": {"bg": "#ffffff", "node": "#3b82f6", "activate": "#16a34a",
              "inhibit": "#dc2626", "contains": "#7c3aed", "edge": "#64748b"},
  "entities": [{"id": "n1", "label": "实体", "kind": "entity",
                "evidence_id": "ev_001", "source_ref": "paper.pdf"}],
  "relationships": [{"id": "r1", "from": "n1", "to": "n2",
                     "kind": "activates|inhibits|contains|parallel|...",
                     "evidence_id": "ev_003", "source_ref": "paper.pdf"}],
  "legend": [{"label": "激活", "kind": "activates"}],
  "annotations": [{"text": "标注", "x": 90, "y": 40}]
}
```

- 无坐标时用确定性网格布局（`ceil(sqrt(n))` 列），同一 spec 两次渲染字节一致。
- 图例与 entities 同源：legend 的 kind 决定配色，改 spec 重跑 render 即重绘。
- 渲染器把 `evidence_id`/`source_ref` 写入 SVG `data-evidence-id`/`data-source-ref`。

## 3. 评分维度 → 自检点

- **实际效果**：实体/关系/方向/层级与来源一致；不出现材料不存在的名称/数值/单位；
  图例配色与数据逐项一致；evidence 可独立复核。
- **使用增益**：改 spec 重跑 render；可编辑 SVG；change_log 记录返工轮次。
- **创新增益**：抽取方法可说明；图例数据驱动；validate 真实运行。
- **可靠体验**：按 SKILL.md 可独立出图；重复运行稳定；异常可识别可处置。
- **生态贡献**：说明/依赖/路径/边界齐全；模板/配色/导出预设可复用；沉淀经验不预写答案。
