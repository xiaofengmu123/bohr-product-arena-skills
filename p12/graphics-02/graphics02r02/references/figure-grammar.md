# 图面语法与箭头/版面规则（figure-grammar）

本文件是 `relation-arrow-fixer` 的图面语义规范，脚本 `scripts/core.py` 按此实现，Agent 按此核对。

## 1. 图元模型

`/app/work/graph.json` 是渲染与校正的唯一图面真相（single source of truth），结构：

```json
{
  "case_id": "…", "mode": "edit|rebuild", "source_svg": "/input/…svg",
  "nodes": [{"id": "nA", "label": "A", "kind": "rect", "x": 120.0, "y": 180.0}],
  "edges": [{"id": "e1", "source": "nA", "target": "nB", "type": "activation"}],
  "corrections": [{"action": "reverse_direction", "edge_id": "e1",
                   "source": "A", "target": "B", "type": "activation",
                   "reason": "方向或箭头类型与真值不符", "evidence_id": "ev_001"}],
  "truth": {"edges": [{"source": "A", "target": "B", "type": "activation"}], "source": "…"},
  "rules": {"direction": "LR", "col_gap": 210, "row_gap": 96, "margin": 60}
}
```

- `mode=edit`：有源 SVG，脚本原位改写（反转方向、改箭头类型、重排坐标），保留原图的其余样式。
- `mode=rebuild`：无 SVG（图片/文字材料），脚本按 nodes/edges 从零构建可编辑 SVG。
- 节点 `id` 与边 `source`/`target` 必须引用已有节点 id；标签 `label` 为图中可见文字。

## 2. 箭头语义（三类，不可混用）

| 类型 | 图面符号 | 语义 | 常见真值别名 |
|-|-|-|-|
| activation | 三角箭头 → | 激活/促进/上调/上下游推进 | act, promotes, 促进, 激活, 上调, up, →, -> |
| inhibition | T 形杠 ⊣ | 抑制/阻断/下调 | inhibit, block, suppress, 抑制, 下调, down, ⊣, -| |
| plain | 无箭头 | 结合/并列/无方向关联 | binding, link, 结合, 无箭头, none |

规则：
1. 真值别名由 `core.normalize_arrow_type` 归一化；归一化后仍不匹配则记 `uncertainty`。
2. **抑制关系绝不能用三角箭头；激活关系不能画成 T 杠；plain 不能带箭头。**
3. 校正动作 `reverse_direction`（反转 source↔target）与 `set_arrow_type`（改写 marker）可叠加。

## 3. 方向与版面规则

1. 方向以 `edge.source → edge.target` 为唯一依据；直线边交换 x1/y1↔x2/y2，贝塞尔边反转控制点
   （`core._reverse_path`），不支持反转的复杂路径记录 degradation 并只改箭头标记。
2. 默认层次布局「左→右」：上游层在左、下游在右；`rules.direction="TB"` 时为「上→下」。
   层由拓扑排序决定（`core.hierarchical_layout`），环内节点置于最深一层并记录 uncertainty。
3. 层内节点等距对齐（`col_gap`/`row_gap`），四周留白 `margin`；布局确定性，同输入同输出。
4. 版面重排不得改变节点标签、边类型与边数量；只改坐标与边端点。

## 4. 证据溯源在 SVG 中的落地

- 每条校正写入 evidence_map，含 `locator`（`<来源>#<结构定位>`）与逐字 `quote`。
- 渲染器把 `evidence_id`/`source_ref` 写到图元属性 `data-evidence-id`/`data-source-ref`，
  使图元与证据可机器复核；`basis="ocr"` 时 sources 标「OCR，需人工复核」。
- evidence_map 的 `maps_to` 指向具体 node/edge 的 `id`；`provenance` 与之一一对应。

## 5. 校验规则（脚本真实执行）

`scripts/main.py validate` 硬错误（非零退出）：
- result.json 缺 `case_id/status/sources/uncertainty/pending_human/change_log`；
- 主产物/导出件（status=ok）文件不存在；
- 可编辑 SVG 不可被 XML 解析；
- PDF 非 `%PDF-` 开头、PNG 非 PNG 魔数；
- evidence_map 任一条目缺 `locator` 或 `quote`。
