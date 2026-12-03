# 关系语义、箭头语法与版面规则（relation-grammar）

本文件是图模型（graph_model.json）、校正计划（audit.json）与渲染器（render）之间的
图形语法约定。Agent 只做判断与填表，脚本按本约定做解析、校验、渲染、回读，双方都
不得改变字段名或值的形状。

## 1. 关系类型 → 箭头语义（唯一映射）

| kind | 端点标记 | 线型 | 方向 | 典型语句 |
|-|-|-|-|-|
| activates | 实心三角（marker-end） | 实线 | from→to | "A activates/promotes B" |
| inhibits | T 形横杠（marker-end） | 实线 | from→to | "A inhibits/suppresses B" |
| binds | 无箭头 | 实线 | 无向 | "A binds B" |
| modifies | 实心圆（marker-end） | 实线 | from→to | "A phosphorylates/ubiquitinates B" |
| transports | 空心三角（marker-end） | 实线 | from→to | "A transports B" |
| indirect | 实心三角 + 虚线 | 虚线 | from→to | "A indirectly affects B" |
| precedes | 实心三角 + 序号 | 实线 | from→to | "first A, then B" |
| contains | 菱形（marker-start） | 实线 | 源端 | "A complex consists of B" |
| parallels | 无箭头 | 无 | 无向 | "A 与 B 并列，无相互作用" |
| unknown | 无箭头 + 灰虚线 | 虚线 | 未定 | 方向/类型无法判定 |

- `from`/`to` 编码**语句语义**而非布局提示："A inhibits B" ⇒ `from=A, to=B,
  kind=inhibits`。几何方向由渲染器决定，回读校验只检查箭头尖端落在语义目标一侧。
- `contains` 建议同时写入 `groups`（嵌套框），成员不在任何组时回读报
  `contains_without_group`；`parallels` 不画边，只靠并排布局表达。
- 抑制≠激活、方向不倒置、包含≠并列：渲染后逐条回读 `data-kind` 与
  `data-from`/`data-to`，与审计结果不一致即 fail。

## 2. 图模型（graph_model.json）

```json
{
  "nodes": [{"id": "n1", "label": "APC", "kind": "protein"}],
  "edges": [{"id": "e1", "from": "n1", "to": "n2", "kind": "inhibits",
             "direction": "A_to_B", "label": "", "corrected": "keep",
             "evidence_id": "ev_001"}],
  "groups": [{"id": "g1", "label": "destruction complex",
              "members": ["n1", "n2"]}],
  "layout": {"direction": "TB", "rank_sep": 100, "node_sep": 60}
}
```

- `id` 是稳定 token，关系与组都引用它；`label` 是图面上印刷的字（源文印法，含
  数值单位时不四舍五入、不编造）。
- `direction` 五态：`A_to_B` / `B_to_A` / `bidirectional` / `unknown` / 省略。
  方向未明写 `unknown`（灰虚线 + 不画箭头），**绝不靠合理性猜**。
- 渲染器是 graph_model 的纯函数：改模型重跑 render 即可重绘，不整张重画。

## 3. 校正计划（audit.json，由 audit 子命令生成）

每条 `decisions` 记录：

```json
{"edge_id": "e1", "verdict": "flip",
 "before": {"from": "n1", "to": "n2", "kind": "inhibits"},
 "after":  {"from": "n2", "to": "n1", "kind": "inhibits"},
 "evidence_id": "ev_001", "gate": "confirmed",
 "quote": "逐字原文", "locator": "paper.pdf p.3 Table 1", "source": "..."}
```

- `verdict` 八态：`keep` / `flip` / `retype` / `flip+retype` / `rewire` / `add` /
  `remove` / `undecidable`。逐边匹配顺序：id → (from,to) 同向 → (to,from) 反向。
- `gate` 三级门控：`confirmed`（证据明确，自动应用）、`inferred`（合理推断，应用但
  标注并写 uncertainty）、`pending_human`（证据不足/冲突，**不自动应用**，原样保留
  并写 uncertainty/pending_human）。

## 4. 内容守恒指纹（fingerprint.json）

校正与重排的唯一硬约束是"不改科学内容"。指纹对节点标签、节点 id、边端点计算
多重集 SHA-256，重排后必须保持不变（允许改变的只有被证据门控批准的边端点与类型）。

- 回读校验独立重算输出 SVG 的指纹，与 `before` 比对：`fingerprint_nodes`、
  `fingerprint_labels` 任一 fail 即失败，不允许"顺手改标签/删节点"。
- 节点标签、实体名、浓度、时间点、单位**不得出现材料中不存在的值**；不确定的实体
  不画或标"推测"，绝不编造。

## 5. 版面重排规则

- 分层：最长路径分层（TB 自上而下），含环时迭代稳定化，反馈边单列并写
  `feedback_edges`。
- 排序：重心法上下交替 4 轮降交叉；坐标 = 层号 × rank_sep、序 × node_sep。
- 结果写 `layout.json`（positions / layers / crossings / feedback_edges），
  `layout_report` 提供重排前后交叉数与重叠数，可量化可复核。
- 全链路确定性：固定排序键、计数器式 ID、不写时间戳、不依赖 hash()/集合遍历顺序。

## 6. 证据溯源（硬要求）

每个关键结论、每条被校正的边都必须有 `locator`（结构化定位：文件+页/节/anchor 或
`node#id`/`edge#id`）与 `quote`（材料逐字原文，只修 PDF 换行）。证据状态五态：
`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`。
缺 locator 或 quote 的边不得应用校正；两来源冲突时两条都记录并标 `conflict`。
