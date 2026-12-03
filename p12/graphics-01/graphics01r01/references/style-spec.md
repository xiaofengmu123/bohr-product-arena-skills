# style_spec.json 规范（可复用样式配置）

`/app/work/style_spec.json` 是系列图的唯一样式真源；改 spec 后重跑 `prompt` 与生图即可重绘。对象目录、素材映射、调色板、字体、图标与逐图构图同源引用，生成图不得使用 spec 之外的配色或图标。

## 顶层字段

```json
{
  "schema_version": "1.0.0",
  "style": {
    "palette": ["#1f77b4", "#d62728", "#2ca02c"],
    "font": "Arial",
    "icon_style": "线性图标，2px 描边，直角端",
    "rendering": "扁平无阴影，1.5px 描边，圆角 4px",
    "summary": {"palette": ["#1f77b4"], "font": "Arial"}
  },
  "objects": {
    "o1": {
      "label": "受体",
      "scientific_meaning": "细胞表面受体",
      "rendering": "胶囊形节点，填充 #1f77b4，白色文字",
      "icon": "assets/receptor.svg",
      "source_ref": "case.json",
      "evidence_id": "ev_001"
    }
  },
  "asset_mapping": [
    {"object_id": "o1", "asset_ref": "assets/receptor.svg",
     "asset_path": "/input/assets/receptor.svg", "used_in": ["fig_1", "fig_2"],
     "evidence_id": "ev_002", "status": "confirmed"}
  ],
  "figures": [
    {"id": "fig_1", "description": "信号通路示意",
     "objects": ["o1", "o2"], "preserve": ["从左到右方向", "节点数 5"],
     "layout": "horizontal", "reference_image": "/input/reference_1.png",
     "evidence_ids": ["ev_004"]}
  ]
}
```

## 字段语义

- `style`：全局视觉规则。`palette` 为有序色板（同类对象取同一色，不得同图不同色）；`font` 为全系列字体；`icon_style` 与 `rendering` 约束图标与画法一致性。
- `objects`：对象目录，键为稳定 `object_id`。每个对象含 `label`、`scientific_meaning`（科学含义，来自材料原文）、`rendering`（画法规则）、`icon`（可选素材）、`source_ref` 与 `evidence_id`（溯源）。
- `asset_mapping`：对象↔素材对应关系，是「素材复用」的核心证据。`used_in` 列出使用该素材的图稿；`status` 用 `confirmed|pending_human|conflict`。
- `figures`：逐图构图规范，驱动 `prompt` 逐图组装。`objects` 是对象 id 列表（数量据此核对），`preserve` 是必须保留的科学内容/方向/节点数，`layout` 是布局方向，`reference_image` 是底稿路径（有则用其重绘统一风格），`evidence_ids` 指向证据。

## 规则

1. 每一条 `objects`/`asset_mapping`/`figures` 关键项都应能映射到 `evidence_map` 中的 `evidence_id`（缺证据时标 `pending_human` 或 `not_reported`）。
2. `palette` 不得出现材料未给出的颜色臆测值；材料未规定时显式写 `not_reported` 并在 uncertainty 说明，用中性灰替代并标注。
3. 同一对象 id 在所有 `figures` 中复用；新增/替换图稿复用已有 `objects` 与 `asset_mapping`，不新建重复对象。
4. 素材文件路径以 `/input/` 实际文件为准；文件缺失时 `status=pending_human`，不伪造路径。
5. `schema_version` 固定 `1.0.0`，供校验器识别可解析的 spec。
