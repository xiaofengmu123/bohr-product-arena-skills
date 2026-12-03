# 契约字段与导出预设

本文件是 `SKILL.md` 的补充，供执行时查阅；正文以 `SKILL.md` 为准。

## 1. result.json 字段语义

| 字段 | 类型 | 语义 |
|---|---|---|
| `case_id` | str | 案例标识，缺失填 `unknown` |
| `status` | str | `complete / partial / failed / insufficient_evidence / input_error` |
| `primary_outputs` | list | 主产物清单，每项 `{path, kind}` |
| `editable_source_files` | list | 可编辑源文件，`{path, kind, layers, editable_text, note}` |
| `export_files` | list | 导出件，含 `format/path/width_px/height_px/dpi/color_space/font_check/tool/status/note` |
| `provenance` | list | 图元级溯源，`{element, kind, evidence_id, source_ref, mapping, version, confirmed}` |
| `evidence_map` | list | 结论级溯源，每条必含 `locator` 与逐字 `quote` |
| `sources` | list | 材料清单 `{ref, path, used_for}` |
| `uncertainty` | list | 每项 `{item, reason, impact, mitigation}` |
| `pending_human` | list | 需人工确认项 |
| `errors` / `degradations` | list | 异常与降级记录 |
| `change_log` | list | `{time, action, detail}`，如实记录修改 |
| `runtime` | dict | `{started_at, case_keys}` |
| `output_contract_echo` | any | 原样回显 case.json 中的 `output_contract` |

## 2. 证据五态

| 状态 | 含义 |
|---|---|
| `confirmed` | quote 逐字支持 claim |
| `inferred` | 合理推断，notes 写明推理链 |
| `pending_human` | 材料不足或歧义，需人工 |
| `conflict` | 两个来源不一致，双方都记录 |
| `not_reported` | 材料未记载，用于显式负向核验（无浓度/无时间点） |

## 3. 导出预设（可复用）

| 用途 | 宽 px | DPI | 色彩空间 | 字体处理 |
|---|---|---|---|---|
| 期刊正文图 | 1600 | 300 | RGB | SVG 内嵌 `<text>`（可编辑），PNG 光栅化 |
| 线稿/机制图 | 2400 | 600 | RGB | 同上 |
| 预览稿 | 1000 | 96 | RGB | 同上 |

导出工具探测顺序：`rsvg-convert` → `inkscape` → `convert`/`magick`；全部缺失时
`export_files` 记 `status:"failed"` + reason，保留 SVG 源文件，不伪造 PNG/PDF。

## 4. 图元与图例同源

`core.py` 内 `NODE_STYLE` / `EDGE_STYLE` 是唯一样式来源：节点与边按 `kind` 取色，
图例按同表生成同一色块/标记。改样式只改一处，`render` 重跑即全局同步。spec 可
用 `legend` 显式覆盖标签，但色/标记仍取自样式表，保证「图例与数据逐项一致」。

## 5. 常见坑

- 抑制 ≠ 激活：`inhibition` 画 T 形短线，`activation` 画箭头，方向由 `from/to` 决定。
- 上游/下游不倒置：先确认材料表述的主谓与箭头方向，再填 `from/to`。
- 包含 ≠ 并列：父子关系用节点 `kind:"group"` + 注释，或拆分子图，不用普通边硬画。
- 不编造基因名/浓度/时间点/单位：材料没有就不画，写 `not_reported`。
- 空数组必须解释：任一数组为空时在对应字段或 `uncertainty` 写明原因。
