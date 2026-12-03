# 规范与 Schema（Conventions）

本文件定义 Skill 的确定性约定、字段 schema 与证据可回查规则。脚本与 Agent 都以此为准。

## 1. 确定性约定（本变体核心）

- **单一事实来源**：`result.json` 的 `evidence`（顶层）由 `result[i].evidence` 投影生成，
  `sources` 由 `material_index.json` 的 `materials` 投影生成；Agent 只填写 `result[i]` 各字段，
  不手改顶层投影字段，避免两处漂移。
- **统一序列化**：所有 JSON 经 `canonical_bytes`（`sort_keys=True`、`ensure_ascii=False`、
  `indent=2`、尾换行）写出。键序按字典序固定，相同语义内容两次运行逐字节一致。
- **无墙钟时间**：`result.json` / `material_index.json` / `contract_meta.json` 不含时间戳；
  运行耗时只写 `work/` 下的运行日志，不进入交付产物。
- **幂等 seal**：`seal` 对同一内容重复执行不追加重复条目（change_log 中 `seal` 条目只保留一条，
  `init` 条目按 seq 重排），两次 seal 输出字节一致。
- **LLM 侧确定性**：温度置 0（或等价贪心解码）；候选按编号字典序逐一处理，不随机抽样；
  判决词汇只用 `应修改` / `应保留` 两个规范值，不含空白变体。

## 2. result.json Schema

顶层字段（`case_id` + 题面统一字段 + 本 Skill 附加字段）：

| 字段 | 类型 | 说明 |
|-|-|-|
| `case_id` | str | 来自 `/input/case.json` 的 `id`/`case_id`，或由候选编号前缀推断，缺省 `unknown` |
| `status` | str | `complete \| partial \| insufficient_evidence \| input_error \| failed`，与实际完成度一致 |
| `result` | array | 主结果：每候选一个对象（见下），顺序按候选编号字典序 |
| `evidence` | array | 顶层证据投影，由脚本在 `seal` 时从 `result[i].evidence` 生成 |
| `uncertainties` | array | 未报告、冲突、权限与适用边界（题面统一字段 `uncertainties`） |
| `sources` | array | 材料来源清单（脚本在 `seal` 时回填） |
| `pending_human` | array | 需人工确认/裁决项 |
| `change_log` | array | `{seq, step, note}` 改动留痕（确定性，无时间戳） |

`result[i]` 候选对象字段（R4 结构化交付要求的六项 + R3 边界保护字段）：

```json
{
  "candidate_id": "C01-1",
  "verdict": "应修改",
  "features": "强调语「值得注意的是」，无信息增量",
  "contextual_function": "强调/过渡，不承担定义、条件或证据边界",
  "evidence": {"locator": "docx ¶12", "quote": "值得注意的是，样本量较小。"},
  "handling_direction": "仅删除强调语，保留样本量小的客观事实",
  "protected": "样本量较小的实证事实（不可损失）"
}
```

- `verdict` 仅取 `应修改` / `应保留` 二值，`null` 仅出现在 partial 骨架中（表示尚未判定）。
- `evidence.quote` 必须是材料原文的逐字子串（经空白折叠后匹配 `material_index.json` 的
  `quote_corpus`）；`evidence.locator` 为可回查定位（如 `docx ¶N`、`case.json candidates[i]`）。
- `features` / `contextual_function` / `handling_direction` / `protected` 必须非空（对已判定项）。

## 3. material_index.json Schema

- `case_id`、`candidates`（规范化排序）、`candidate_count`
- `materials`：输入材料清单（`path` / `name` / `kind`）
- `docx`：每个 docx 的段落数、高亮锚点数
- `paragraphs`：正文段落（`n` 编号 + `text` + `highlighted` 高亮片段）
- `highlighted_spans`：文档顺序的黄色高亮片段
- `suggested_alignment`：仅当候选数与高亮数相等时按序配对，标注为启发式、需 Agent 确认
- `quote_corpus`：归一化后的全文语料，供 quote 子串校验
- `docx_errors` / `case_parse_error`：解析异常如实记录

## 4. 证据可回查规则

1. `quote` 必须逐字来自材料（docx 正文、case.json、task.md 或材料文本）；空白折叠后必须
   是 `quote_corpus` 的子串，否则 `check` 报告 `证据不可回查（疑似编造）`。
2. `locator` 指向具体位置；引用 `docx ¶N` 时 `N` 须在段落范围内。
3. 候选编号、判决、依据必须能回到原稿核对；不得改写原文、不得扩大候选范围（越界候选由
   `check` 报 `coverage.extra`）。
4. 材料缺失或无法解析时，对应 `uncertainties` 标注，不凭文件名或领域标签补造内容。

## 5. 状态语义

| status | 含义 |
|-|-|
| `complete` | 全部候选已判定、字段齐全、证据可回查、无悬空/越界/冲突未决 |
| `partial` | 有候选未判定或存在未解决的局部缺口，但仍交付可读产物 |
| `insufficient_evidence` | 材料不足或候选清单缺失，无法完成判定 |
| `input_error` | case.json 缺失/坏 JSON/坏编码导致输入不可用 |
| `failed` | 运行时或脚本层面失败（保留骨架，记录 errors） |

`seal` 会按校验结果把 `status` 收敛为 `complete` 或 `partial`，不与 Agent 声明冲突时保留诚实值。
