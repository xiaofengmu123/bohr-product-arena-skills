# 关系图箭头与版面语法（figure-grammar）

## 1. 箭头端点语义（kind → 视觉编码）

| kind | 视觉 | 典型同义词（normalize 后归并） |
|-|-|-|
| activation | 实线 + 实心箭头 → | activates/promotes/upregulates/induces/stimulates/促进/激活/上调/诱导 |
| inhibition | 实线 + 端点横杠 ⊣ | inhibits/suppresses/downregulates/blocks/represses/抑制/下调/阻断 |
| bidirectional | 实线 + 两端箭头 ↔ | binds/interacts/associates/bidirectional/结合/相互作用/双向/互作 |
| contains | 虚线 + 空心箭头 | contains/part_of/includes/composed/nested/component/包含/组成/属于 |
| flow | 实线 + 实心箭头 → | flow/leads/produces/converts/output/input/proceeds/流程/流向/产生/转化 |
| unknown | 灰虚线 + 无箭头 | 无法判定时使用，交人工确认 |

`bidirectional` 无方向性（倒置不算错）；其余 kind 均视为有向，方向倒置必须校正。

## 2. 校正动作（corrections[].action）

- `flip_direction`：边 (A→B) 与权威 (B→A) 反向，倒置方向。
- `change_kind`：类型错误（如 inhibition 应为 activation）。
- `set_kind`：原图边类型缺失（unknown），据权威补类型。
- `rewire`：端点重接（from/to 与权威不一致且非简单倒置）。
- `add_edge`：图中缺失的权威边。
- `remove_edge`：图中存在但权威未记载的边；**默认 pending_human 不删除**，交人工。

每条校正必含 `before` / `after` / `evidence_id` / `status` / `reason`。

## 3. 校正置信阶梯（防编造）

| status | 含义 | 是否自动应用 |
|-|-|-|
| confirmed | 权威明确 + 原图清晰 | 是 |
| inferred | 合理推断（如边类型缺失） | 是，但标注并写 uncertainty |
| pending_human | 需人工（端点未知/冲突/多余边） | 否，原样保留 |
| conflict | 两来源不一致 | 否，两来源都记录 |
| not_reported | 材料未记载（显式负向核验） | 否 |

## 4. 版面规则与度量

- 分层：最长路径分层（LR 默认，可 TB）；回边（反馈环）单列，不参与分层排序。
- 排序：downward/upward 重心排序交替 4 轮，降低边交叉；同重心按原序稳定。
- 回退：无层结构（孤立节点/无向）用 sqrt 网格，稳定顺序。
- 度量 `layout_report`：`node_overlaps`（节点矩形重叠数）、`edge_crossings`
  （边交叉数）、`nodes`、`edges`；校正前后对比应量化改善。

## 5. 可编辑 SVG 规范

- 根节点 `data-schema="relgraph-svg/v1"`、`data-figure-id`。
- 节点：`<g class="node" data-object-id data-evidence-id>`，含 `<rect>` + `<text>`。
- 边：`<g class="edge" data-edge-id data-from data-to data-kind data-evidence-id data-corrected>`，
  箭头/横杠用自包含 `<path>`/`<line>` 画出，不依赖 marker，便于机器复核。
- `data-corrected="true"` 标记本版被校正的边；`kind=unknown` 用灰虚线且无箭头。

## 6. 证据溯源

- `evidence_map` 每条必含 `locator`（结构化定位）与 `quote`（逐字原文），缺一 validate 报错。
- 节点/边来源 `basis=svg`，权威来源 `basis=text`，校正 `basis=diff`，识读 `basis=ocr/vision`。
- 冲突不隐藏，不虚构引用、DOI、数值、基因名、浓度、时间点或单位。
