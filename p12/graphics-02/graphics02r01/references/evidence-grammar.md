# 证据溯源语法（evidence-grammar）

本文件定义 model.json 中 `evidence_map` 的细粒度结构与逐字引文核验规则，是本
Skill「证据溯源强化」变体的核心。Agent 负责判断与填写，脚本（`check` /
`validate`）负责机器校验；任何一方不得改变字段名或值的形状。

## 1. 设计原则

1. **一个断言一条证据**：不把「实体存在 + 关系类型 + 方向」合并成一条；每条
   evidence 只声明一个可独立核验的原子结论，粒度由 `claim_kind` 标注。
2. **逐字引文是硬约束**：`quote` 必须是来源材料的逐字子串（只修 PDF 断行连字
   符），`check` 会用来源索引做子串核验；关系缺 quote 直接拒画。
3. **双向互指**：evidence 用 `maps_to` 指向图元（entity/relation/group id），
   图元在 SVG 上带 `data-evidence-id` 指回 evidence；两条链路都能机器复核。
4. **负向核验同样留痕**：材料「未记载」的浓度/时间点/单位写成 `status:
   not_reported` 的 negative 证据，防止编造。
5. **冲突不隐藏**：同一结论两来源矛盾时都记录，用 `conflicts_with` 互指。

## 2. evidence_map 条目结构

```json
{
  "id": "ev_r2d",
  "claim_kind": "relation_direction",
  "claim": "APC 激活 Axin（A→B）",
  "subject": "e3", "predicate": "activates", "object": "e4",
  "source_ref": "paper.pdf",
  "basis": "text",
  "locator": {"file": "paper.pdf", "page": 3, "section": "Results",
              "anchor": "para 2", "line": 12},
  "quote": "APC activates Axin",
  "quote_sha256": "<sha256>",
  "status": "confirmed",
  "maps_to": ["r2"],
  "conflicts_with": [],
  "notes": ""
}
```

字段语义：

| 字段 | 必填 | 说明 |
|-|-|-|
| `id` | 是 | 稳定 id（`ev_` 前缀），被图元 `evidence_id` 引用 |
| `claim_kind` | 是 | 细粒度结论类型（见 §3） |
| `claim` | 是 | 用自然语言写清该断言（含方向/类型/数值） |
| `subject`/`predicate`/`object` | 关系类证据 | 三元组，与关系表 from/type/to 对齐 |
| `source_ref` | 是 | 来源文件引用（如 `paper.pdf`），对应 sources 索引 |
| `basis` | 是 | `text`（文本层）/ `ocr`（OCR 识别）/ `image`（看图识别）/ `case_json`（案例说明） |
| `locator` | 是 | 结构化定位：`file` + `page`/`section`/`anchor`/`line` 至少两项 |
| `quote` | 是* | 逐字原文；`negative`/`not_reported` 除外 |
| `quote_sha256` | 推荐 | 归一化 quote 的 sha256，防篡改 |
| `status` | 是 | 六态（见 §4） |
| `maps_to` | 推荐 | 指向的图元 id（entity/relation/group） |
| `conflicts_with` | 可选 | 与之矛盾的 evidence id 列表 |
| `notes` | 可选 | 推理说明（`inferred` 时必写推理链） |

\* 关系证据（`relation*`/`hierarchy`/`temporal`）的 quote 为**硬必填**；实体
证据缺 quote 降级为 warn（图可画但如实标注 unverifiable）。

## 3. claim_kind 细粒度分级（本版差异化设计）

| claim_kind | 断言内容 | 典型 maps_to |
|-|-|-|
| `entity` | 实体存在与命名（label/type） | 实体 id |
| `entity_synonym` | 同义/缩写等价（如 β-catenin = CTNNB1） | 实体 id |
| `relation` | 两实体存在相互作用（不含类型/方向） | 关系 id |
| `relation_type` | 关系类型（9 种之一） | 关系 id |
| `relation_direction` | 方向（A_to_B/B_to_A/bidirectional/unknown） | 关系 id |
| `hierarchy` | 包含/组关系（contains/parallels） | 组 id |
| `temporal` | 时序（precedes） | 关系 id |
| `value_unit` | 数值/单位/浓度/时间点（逐字保真，不四舍五入） | 实体或关系 id |
| `legend` | 图例项与配色映射 | 图例元素 |
| `layout_constraint` | 版面/子图/方向约束（来自 case） | 布局 |
| `style_rule` | 画法/字体/标记规范（来自 case） | 布局 |
| `arrow_correction` | 箭头校正决策：原错误 vs 校正后 vs 依据 | 关系 id |
| `negative` | 显式负向核验（材料未记载什么） | 无（`maps_to: []`） |

### 箭头校正（arrow_correction）的固定写法

当案例给了错误图需校正时，每条校正都写一条 evidence，`notes` 记录 before/after：

```json
{
  "id": "ev_fix1", "claim_kind": "arrow_correction",
  "claim": "原图 r3 方向倒置，已由 B→A 校正为 A→B",
  "subject": "e4", "predicate": "inhibits", "object": "e5",
  "locator": {"file": "draft.svg", "anchor": "edge r3"},
  "quote": "Axin inhibits beta-catenin",
  "status": "confirmed",
  "maps_to": ["r3"],
  "notes": "before: B_to_A（错误）；after: A_to_B（据来源第2行）"
}
```

## 4. status 六态

| status | 含义 | 处置 |
|-|-|-|
| `confirmed` | quote 逐字支持 claim | 正常画 |
| `inferred` | 合理推断，notes 写推理链 | 画，但 uncertainty 记录 |
| `pending_human` | 需人工确认 | 画或标「推测」，pending_human 记录 |
| `conflict` | 两来源矛盾 | 画更具体引文支撑版，双方进 uncertainty |
| `not_reported` | 材料未记载（负向核验） | 不画该内容，防编造 |
| `ocr_uncertain` | OCR 识别不确定 | 标「OCR，需人工复核」，sources 标注 |

## 5. 逐字引文核验（脚本强制）

`extract` 生成 `sources_index.json`（含 `raw_corpus`：`{源文件: 归一化全文}`）。
`check --model model.json --index sources_index.json` 对每条有 quote 且
`source_ref` 命中语料的 evidence 执行：

```
normalize(quote) in normalize(source_corpus[source_ref])
```

`normalize` 折叠空白并修复 PDF 断行连字符（`-\n` → 空）。不满足即报
`quote_not_verbatim` error。没有来源索引时只做结构校验（quote/locator 非空），
不声称已核验。

## 6. 与图面的双向互指

渲染器把每条 evidence 的以下属性写入对应 SVG 图元：

- `data-evidence-id`：证据 id
- `data-claim-kind`：结论粒度
- `data-source-ref`：来源文件
- `data-locator`：JSON 编码定位
- `data-quote`：逐字原文（超 120 字符截断）

`verify` 逐边/逐节点检查 `data-evidence-id` 存在，形成「图元 ↔ 证据」双向链。
