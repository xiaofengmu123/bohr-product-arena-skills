# 契约与溯源规范（Conventions）

本文件定义 result.json / material_index.json 的 schema、五类证据分箱与防御性表达审计的判定口径。
SKILL.md 是流程入口，本文件是流程落地时的字段与语义依据。

## 1. result.json schema

顶层键 = `case_id` + output_contract 全部字段 + 固定附加字段。固定字段语义：

| 键 | 类型 | 语义 |
|-|-|-|
| `case_id` | string | 来自 case.json 的 `id`/`case_id`，缺省用文件名 |
| `status` | string | `complete` / `partial` / `insufficient_evidence` / `input_error` / `failed` |
| `deliverable` | string | 讨论正文路径，默认 `/app/output/discussion.md` |
| `sources` | array | 每条 claim 的来源：`claim_id`、`kind`、`text`、`locator`、`quote` |
| `uncertainty` | array | 待核实/冲突/缺失项：`item`、`kind`、`disposition` |
| `pending_human` | array | 需作者人工确认项：`item`、`reason` |
| `change_log` | array | 每次改动：`ts`、`step`、`note` |
| `errors` / `degradations` | array | 输入/运行错误与降级记录（如实、不隐藏） |
| `runtime` | object | `start` / `end` / `seconds` |

output_contract 字段**原样回填全部键**：未知键不删不改名；未知类型给 `null`/`[]`/`0`/`false`
按类型占位。最终状态判定的硬门槛：deliverable 已产出、evidence/audit/check 报告全部 `ok`、
契约字段无残留 null，才允许 `complete`。

## 2. material_index.json schema

`scripts/main.py init` 落盘骨架，模型在 Step 1 填充：

```json
{
  "case_id": "C01",
  "claims": [],
  "outline_points": [],
  "citations": [],
  "conflicts": [],
  "gaps": []
}
```

每条 claim 必需字段：

| 字段 | 说明 |
|-|-|
| `claim_id` | 稳定 id，如 F1 / B2 / N1 / O3 / FU1 / L1（按 kind 前缀） |
| `kind` | 五类之一，见下 |
| `text` | 一句话重述（供正文对照与审计匹配） |
| `locator` | 材料位置，如 `materials/record.md#L12` 或 `outline.md#L3` |
| `quote` | 材料**逐字原文**（含数值/单位/原措辞），取不到标 `[无法解析]` |

`quote` 必须来自材料原文字串，不得改写数值或措辞；这是审计与数值溯源的唯一基准。

## 3. 五类证据分箱（本包的核心语义）

| kind | 含义 | 正文处置 | 反模式 |
|-|-|-|-|
| `fact` | 材料观察/测量到的研究发现 | 直接陈述，保持材料支持的力度 | 无据加“可能/或许”弱化 |
| `boundary` | 设计边界：纳入标准、方法范围等 | 表述为适用边界，不写成缺陷 | 写成“本研究不足” |
| `negative` | 实际观察到的阴性/无差异结果 | 如实报告为一项发现 | 道歉式弱化或删除 |
| `open` | 提纲中待核实/需检验/尚不确定的问题 | “尚需检验 / 有待进一步研究” | 写成“本研究的缺陷是……” |
| `future` | 未来研究建议 | 作为后续工作表述 | 与 open 混为一谈 |
| `limitation` | 材料**真实报告**的限制 | 如实保留 | 把未报告的信息写成限制 |

提纲中的“会不会还有别的因素”“待核实”“需进一步确认”等条目**一律归 `open`**，不得归
`limitation`。这是“冗余防御性表达预防”的第一道防线。

## 4. 防御性表达审计（audit）判定口径

脚本产出**候选清单**（不替模型下结论），模型逐条复核：

| 候选 | 触发条件（示意） | 处置 |
|-|-|-|
| `downgrade_candidates` | 含 hedge 词（可能/或许/may/might…）且带数值 | 回到材料，若 fact 有强支持则恢复力度 |
| `upgrade_candidates` | 含缺陷词（不足/局限/未控制/confound…）且自我指涉（本研究/our study） | 若对应 claim 是 open 则改为开放问题 |
| `vague_caveat_candidates` | 缺陷词 + hedge 词同时出现（如“可能受未知混杂影响”） | 删除或替换为材料报告的具体边界 |
| `unmatched_numbers` | 正文数值在索引 quote 池中找不到 | 回到材料核实或删除 |
| `supported_defects` | 已报告的 boundary/negative/limitation 未在正文出现 | 确认关键边界未被删除 |

## 5. 正文干净交付约定

- 讨论正文 `/app/output/discussion.md` 是可直接编辑的 Markdown，含段落与层级。
- 正文**不附**来源表、证据映射表、自评表、`[S:]`/`[C:]` 内嵌标记；这些信息只进 result.json。
- 确实无法确认的正文位置才用 `[待确认]`/`[缺失]` 内联标注，并同步写入 `uncertainty`。
- 字数以案例 `word_range`/`word_count`/`length` 为准；脚本 `check` 输出 cjk_chars /
  latin_words / total_tokens 供复核，不对口径做硬性判定（不同案例口径可能不同）。

## 6. 复现与确定性

- 同一输入两次运行结果一致：文件列表按路径排序、JSON 输出 `sort_keys=True`、时间戳只进
  change_log/runtime，不参与内容决策。
- 脚本只用 Python 标准库；无网络、无随机、无外部依赖。
