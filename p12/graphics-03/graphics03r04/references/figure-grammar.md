# 图面语法与局部修改规范（figure-grammar）

本文件定义 `figure_spec.json` 的字段、SVG 分层约定、证据锚点与版本保护不变量，供 Agent
抽取与渲染时逐项对照。所有示例均为**示意**，不是任何正式案例的答案。

## 1. figure_spec.json 结构

```json
{
  "meta": {"title": "示意图标题", "width": 1600, "height": 1000,
           "version": "v1", "font_family": "sans-serif"},
  "entities": [
    {"id": "n1", "label": "蛋白A", "kind": "protein",
     "x": 200, "y": 300, "w": 120, "h": 48,
     "fill": "#eef3fb", "stroke": "#1f4e79",
     "evidence_id": "ev_001", "source_ref": "paper.pdf"}
  ],
  "relations": [
    {"id": "r1", "from": "n1", "to": "n2", "type": "activation",
     "label": "激活", "evidence_id": "ev_002", "source_ref": "paper.pdf"}
  ],
  "legend": [
    {"id": "lg1", "label": "激活", "color": "#1f4e79",
     "evidence_id": "ev_003", "source_ref": "paper.pdf"}
  ],
  "annotations": [
    {"id": "a1", "text": "图 A", "x": 40, "y": 40, "font_size": 13}
  ]
}
```

- `id` 是**稳定主键**：改标签/颜色/方向不得改 id（见 §4）。
- `x/y` 可省略：省略时渲染器按实体顺序做确定性网格布局（不改乱已有坐标）。
- `relations.type` 决定箭头样式，取值与含义见 §2。

## 2. 关系类型 → 箭头样式

| type | 含义 | 箭头样式 |
|-|-|-|
| activation / upstream / downstream / causal / temporal | 激活、上下游、因果、时序 | 实线 + 实心箭头 `marker-end=arrow` |
| inhibition / inhibit / suppress / repress / negative | 抑制、负调控 | 实线 + 端竖杠 `marker-end=bar` |
| mapping / maps / dashed | 数据或对象映射 | 虚线 + 实心箭头 |
| containment / contains / part_of / member / include / 包含 / 并列 / binding / parallel | 包含、并列、绑定 | 点线（结构关系，无方向箭头） |

新增关系类型时同步修改 `core_impl.py` 的 `relation_style`，并重跑 `selftest.py`。

## 3. SVG 分层与证据锚点

渲染产物固定四层，便于局部修改与机器复核：

```text
<svg data-spec-sha1="..." data-version="v1">
  <g id="layer-entities">   实体矩形 + 标签
  <g id="layer-relations">  关系线段 + 箭头 + 中点标签
  <g id="layer-legend">     图例色块 + 文本
  <g id="layer-annotations">编号/单位/额外标注
```

每个图元都带可机器复核的证据锚点：

- `data-evidence-id="ev_001"` → 对应 evidence_map 条目；
- `data-source-ref="paper.pdf"` → 对应 sources 条目；
- `data-kind="entity|relation|legend|annotation"` → 图元类型。

`svg_inventory` 会统计各层元素数与带证据锚点的图元数，用于验证「每个图元可溯源」。

## 4. 局部修改与版本保护不变量

1. **稳定 id**：id 一旦产生不得更改；diff 以 id 为键区分「修改」与「删除+新增」。
2. **确定性渲染**：同一 spec 两次 render 产出字节级一致的 SVG（`data-spec-sha1` 相同）。
3. **patch 只改变更集**：`diff` 输出 `added/modified/removed_entities`、
   `added/modified/removed_relations`、`legend_changed`、`unchanged_*`；`patch` 仅替换
   变更图元，未变图元字节级保留。
4. **先快照后改**：每次改 spec 前执行 `snapshot`；`/app/work/versions/index.json` 按时间
   追加 manifest（含 time/label/spec/svg/files），供回滚。
5. **版本递增**：`meta.version` 与快照一一对应；`change_log` 只追加不删除。

## 5. 布局与图例同源

- 图例项必须来自 spec 的 `legend`，其 `color` 与实体的 `fill/stroke` 或关系样式同源；
  改数据表分类后应同步改 `legend` 与相应实体，禁止手写一份与数据脱节的图例。
- 单位、时间点、浓度只写进 `annotations` 或实体 `label`，且必须有对应 `evidence_id`
  与逐字 quote；没有来源时使用 `not_reported`，不得臆造。
