# 输出契约与数据约定（Conventions & Schema）

本文件定义 `/app/output/result.json`、`/app/output/revised_discussion.md` 的字段与证据约定，
供 Agent 运行时按此填写，也供 `scripts/main.py evidence|check|merge` 机械校验。

## 1. result.json 顶层结构

```json
{
  "case_id": "challenge-44dab433 或 case.json 的 id/case_id",
  "result": {
    "text": "完整修订后的讨论正文（DW01 主产物，也写入最终响应）",
    "revision_summary": "主要改动说明：改了哪几处、为什么、材料依据",
    "unchanged": false
  },
  "evidence": [],
  "preserved_limits": [],
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "sources": [],
  "uncertainties": [],
  "pending_human": [],
  "change_log": [],
  "errors": [],
  "degradations": [],
  "inputs": { "...": "见第 4 节" }
}
```

- 题目 `case.json` 若给出 `output_contract`，其**全部字段**必须原样回填到顶层（缺值给
  `null`/`[]`，不改名、不删键、未知键不动）。`scripts/main.py init` 会自动补占位。
- 固定字段（`case_id`/`status`/`result`/`evidence` 等）不得被 output_contract 覆盖。

## 2. evidence —— 逐改动证据（R1/R2/R3 的核心）

每条改动对应一条 evidence 记录，字段如下：

| 字段 | 含义 | 要求 |
|-|-|-|
| `change_id` | 改动唯一编号，如 `c1`、`c01` | 必填 |
| `locator` | 原稿定位，如 `原稿.md:12` 或 `段落3` | 必填 |
| `quote_before` | 原稿被改处的**逐字原文** | 必填，须能在原稿中逐字找到 |
| `quote_after` | 修订后文字 | 必填（删除时给 `""`） |
| `kind` | `remove_hedge` / `rephrase` / `keep_limit` / `keep_as_is` / `restore` | 必填，枚举受限 |
| `reason` | 改动理由 + 材料依据（对应 claims） | 必填 |
| `material_refs` | 材料索引 `claims` 的 `claim_id` 列表 | 必填（确无依据时给 `[]` 并写 `reason` 说明） |
| `status` | `confirmed` / `pending` | 必填；`pending` 表示待人工复核 |

- `remove_hedge`：删除无据疑虑 / 空泛退让 / 先立再否的强主张。
- `rephrase`：改写拗口表达但保留事实与必要限定。
- `keep_limit`：确认为必要科学限定，保持或仅微调措辞（必须保留）。
- `keep_as_is`：原稿该处本就合适，不做修改（体现"可保持原样"）。
- `restore`：发现被前稿误删的必要信息，恢复回来。

## 3. preserved_limits —— 边界保护清单（R2/S 边界保护）

逐条登记**必须保留**的内容，让作者与评审可复核"未误删"：

| 字段 | 含义 |
|-|-|
| `id` | 唯一编号，如 `p1` |
| `category` | `negative_result` / `real_limitation` / `data_point` / `comparison` / `scope` / `author_advice` |
| `quote` | 该保留项在原稿中的逐字原文 |
| `disposition` | `retained`（原文保留）/ `rephrased`（改写但语义保留） |
| `revised_quote` | `rephrased` 时必填修订稿中的对应文字；`retained` 给 `""` |

`check` 脚本会核对：`retained` 项的 quote 仍出现在修订稿中；`rephrased` 项的
`revised_quote` 出现在修订稿中。缺失即告警，防误删阴性结果、真实限制、数据或授权范围。

## 4. inputs —— 复现记录（S 复现记录 20 分）

```json
"inputs": {
  "case_path": "/input/case.json",
  "materials": ["/input/materials/研究记录.md", "/input/materials/原稿.md", "/input/materials/编辑要求.md"],
  "original_draft_text": "完整原稿正文（用于逐字 quote 校验与复现）",
  "original_draft_locator": "/input/materials/原稿.md",
  "revised_draft_path": "/app/output/revised_discussion.md"
}
```

- `original_draft_text` 必须为原稿**完整原文**（可含换行；脚本按空白归一化匹配）。
- 不得把修订稿写入 `original_draft_text`；否则 quote 校验失去意义。

## 5. sources / uncertainties / pending_human / change_log

- `sources`：每条引用的来源（材料位置 + 引用条目），merge 时由 evidence 自动汇总。
- `uncertainties`：`[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]` 等项，须逐条说明原因。
- `pending_human`：必须人工定夺的事项（材料冲突、授权范围边界不清、疑似关键证据缺失等）。
  有 `pending_human` 时 `status` 不得为 `complete`。
- `change_log`：每次改动 `{ts, step, note}`；从 init 骨架到 merge 收口全程留痕。

## 6. status 判定

| 条件 | status |
|-|-|
| 输入目录不存在或空 | `insufficient_evidence` |
| case.json 坏 JSON/坏编码 | `input_error` |
| 修订稿已产出，但存在待复核证据或 pending_human | `partial` |
| 修订稿已产出，evidence/check 无 issue、无 pending | `complete` |

诚实原则：**不得虚标 `complete`**；宁可 `partial` 并写明局限，也不编造数据或结论。
