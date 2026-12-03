# 关系图语法：箭头语义与版面规则

本文是 `sci-arrow-relayout` 的渲染规范，规定关系图元、箭头语义、版面算法与 SVG
分层约定。脚本与图稿都以此为准，改动需同步更新 `scripts/core_impl.py`。

## 1. 关系图元

| 图元 | 含义 | 几何 |
|---|---|---|
| node | 实体（基因/蛋白/分子/过程/数据结构） | 圆角矩形 + 文字标签 |
| edge | 两实体间的关系 | 直线（可带箭头/端点标记） |
| label | 边的说明（如 "磷酸化"） | 居中文字 |
| legend | 图例（箭头类型） | 右上角框 |

节点 `kind` 仅用于配色区分，不改变语义：`entity`（默认）、`complex`、`process`、
`data`。禁止把 kind 当作关系类型使用。

## 2. 箭头语义（关系类型 → 端点标记）

| 关系类型 | 语义 | 端点标记 | 颜色 |
|---|---|---|---|
| `activation` | 激活/促进/诱导/磷酸化 | 实心三角箭头（→） | 深青绿 `#1f7a63` |
| `inhibition` | 抑制/阻断/下调/拮抗 | T 形平头（⊣） | 暗红 `#c0392b` |
| `binding` | 结合/互作/关联/形成复合体 | 无箭头（—） | 深蓝 `#2f5d94` |
| `contains` | 包含/组成/隶属 | 源端空心菱形（◇—） | 棕黄 `#b0811a` |
| `undefined` | 未判定（缺证据） | 无箭头 + 虚线 | 灰 `#6b7280` |

**校正铁律**：激活 ≠ 抑制；方向（source→target）不可倒置；包含 ≠ 并列；结合不画
单方向箭头。任何「抑制」被画成实心箭头、「A 激活 B」被画成 B→A，都属于必改错误，
必须在 `change_log` 与 provenance 中记录原值与新值。

## 3. 方向与校正确认

- 断言方向 `A --relation--> B` 表示 source=A、target=B；若图中边为 B→A，判定
  `reversed=true`，交换端点。
- 类型以材料逐字原文为准；无法判定时保留 `undefined` 并写 `uncertainty`，不得
  臆造关系类型。
- 每条被校正的边保留 `original`（校正前 source/target/type）与 `correction_note`
  指向证据 id，实现可追溯。

## 4. 版面算法（确定性）

| 模式 | 触发 | 规则 |
|---|---|---|
| `layered`（默认） | 任务含「重排/版面/布局/re-layout」 | 最长路径分层；同层按标签字典序稳定排序；x=层距，y=层内位次 |
| `preserve` | 仅箭头校正、原坐标可用 | 保留原坐标，仅做确定性去重叠（先右移、再换行下移） |
| `grid` | 无层级结构 | 按 sqrt(n) 网格，标签排序 |

- 所有排序使用显式稳定键（label/id），不依赖 `hash()` 或集合遍历顺序，保证同输入
  同布局。
- 固定常量：`NODE_W=150`、`NODE_H=56`、`LAYER_DX=230`、`LAYER_DY=104`、
  `MARGIN=60`；默认画布 1600×1000。

## 5. SVG 分层与溯源约定

SVG 由下到上分层，图层 id 固定，便于程序与人工定位：

```
layer-edges   # 关系边（先画，压在节点下）
layer-nodes   # 节点圆角矩形
layer-labels  # 节点文字标签（可编辑 text）
layer-legend  # 图例
layer-meta    # metadata（case_id / source_file / deterministic）
```

- 所有标签用 `<text>`，不用 path 描边，保证「改标签不整张重画」。
- 图元携带 `data-evidence-id`、`data-source-ref`；被校正的边加 `data-corrected="true"`。
- `<metadata>` 内嵌 `{"deterministic": true}`，标记该图稿由确定性管线产出。

## 6. 与证据映射的互指

- `evidence_map[i].maps_to` 指向 node/edge id。
- `provenance` 每个元素含 `element`（图元 id）、`evidence_id`、`source_ref`、
  `mapping`、`confirmed`。
- 校验器要求：每条 evidence 必须有 `locator` 与逐字 `quote`；每条 provenance
  `confirmed=true` 时必须能定位到 evidence。
