# 图面语法与箭头语义（figure-grammar）

本文件定义关系图渲染器的图元语法、箭头端点语义、版面规则与溯源属性。渲染器是
`figure_spec.json` 的纯函数：同一 spec 重复渲染得到字节一致的 SVG。

## 1. 规范化图模型

`figure_spec.json` 的 `graph` 字段是唯一事实源：

```json
{
  "nodes": [{"id": "A", "label": "KinaseX", "kind": "entity", "x": 60, "y": 60}],
  "edges": [{"id": "e001", "source": "A", "target": "B", "type": "activation",
             "label": "", "direction": "forward"}]
}
```

- `id` 必须是稳定唯一标识（内部用 `n001…` / `e001…` 计数器式分配）。
- `kind ∈ {entity, complex, process, data}`，超出范围归一为 `entity`。
- `type ∈ {activation, inhibition, binding, contains, undefined}`，超出范围归一为
  `undefined`（灰虚线），绝不静默假设为激活。
- `direction ∈ {forward, bidirectional}`，其余值视为 `forward`。
- 节点坐标缺失时由布局算法回填；`x`/`y` 为左上角，节点矩形 150×56。

## 2. 箭头端点语义（抑制≠激活、方向不倒置）

| type | 端点形态 | 颜色 | 含义 |
|---|---|---|---|
| activation | 实心三角箭头 `→` | #1f7a63 | 激活/促进/上游驱动 |
| inhibition | T 形平头 `⊣` | #c0392b | 抑制/阻断/下调 |
| binding | 无箭头直线 `—` | #2f5d94 | 结合/互作/无向关联 |
| contains | 源端菱形 `◇—` | #b0811a | 包含/组成/隶属 |
| undefined | 虚线无箭头 | #6b7280 | 证据不足，待人工确认 |

关键规则：**端点语义与语义方向必须和证据一致**。`A ⊣ B`（A 抑制 B）与
`B → A`（B 激活 A）是不同断言；文本「X 抑制 Y」时，若原图是 `Y → X`，必须翻转为
`X ⊣ Y` 并记录 `original` 与 `corrected=true`，不得只改端点不改方向。

## 3. 版面规则

- **layered**（默认，任务要求「重排/重画/版面/布局」时启用）：最长路径分层
  （Kahn 拓扑排序）；有环时未入队的节点确定性归入下一层，避免全部挤在 0 层。
  层内按 label 排序。纵向间距 104，横向间距 230，边距 60。
- **preserve**：保留原坐标，只做确定性去重叠（右下推进）。
- **grid**：`ceil(sqrt(n))` 列网格，用于无层结构的兜底。
- 任一种布局失败/无坐标时，回退网格布局；布局只改变坐标，**不改变节点数与边关系**。

## 4. SVG 结构（分层、可编辑）

```
<svg>                          # 根：width/height/viewBox
  <defs>                       # 四种 marker + T 形平头 marker
  <g id="layer-edges">         # 边（line + marker + 可选 label）
  <g id="layer-nodes">         # 节点矩形
  <g id="layer-labels">        # 节点文本（<text>，可直接改文字）
  <g id="layer-legend">        # 图例（由 edges 类型驱动，同源）
  <g id="layer-meta">          # <metadata>：case_id/source_file/format/nodes/edges
</svg>
```

- 节点标签是真实 `<text>`，改标签不必整张重画；图例由实际出现的关系类型驱动，
  改 `type` 后图例同步更新。
- 图元溯源属性：`data-evidence-id`、`data-source-ref`、`data-corrected="true"`、
  `data-source-format`，使图元↔证据可机器复核。
- `undefined` 边用虚线 `stroke-dasharray="6 5"` 且无箭头，明确「待人工」。

## 5. 证据五态与 claim_kind

- `claim_kind ∈ {entity, relation}`：entity 记录实体来源，relation 记录关系断言。
- `status ∈ {confirmed, inferred, pending_human, conflict, not_reported}`：
  `confirmed`=逐字 quote 支持；`inferred`=合理推断（notes 写推理）；`pending_human`=
  需人工；`conflict`=两来源不一致（都记录）；`not_reported`=材料未记载（显式负向核验）。
- 每条 evidence 必须含 `locator`（page/section/anchor 或 node#id/edge#id）与 `quote`
  （逐字原文）；`basis ∈ {text, diagram, ocr, vision}`，非 text 来源需标注「需人工复核」。

## 6. 文本关系抽取（启发式）

对中文/英文关系动词（激活/抑制/结合/包含及其英文近义词）做正则匹配，取动词前后
最近的实体词段作为 source/target。该方法只能给「候选断言」，产物 `basis="text"` 且
`notes` 标注「需复核方向」；不匹配任何动词时不得臆造关系，写 `not_reported`。
