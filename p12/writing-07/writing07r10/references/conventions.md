# 契约与约定（Conventions & Schema）

本文定义 Skill 的输入/输出契约、TDR 结构、动作分类与证据格式。运行时以本文为准。

## 1. 输入契约

- 固定入口：`/input/case.json`（当前轮请求、历史、附件、可能的 output_contract）与
  `/input/task.md`（题目约定）。
- 附件可能在 `/input/` 或 `/input/materials/` 子目录；相对路径按 `/input/` 解析。
- 只使用给定材料，不联网、不依据文件名或领域标签补造内容。
- `scan` 会容错规范化任意键名（见 `core_impl.normalize_case`）：request/history/
  attachments/output_contract 均支持多键名别名；坏 JSON、空目录写诚实结果不崩溃。

## 2. 输出契约（result.json）

顶层键 = `case_id` + 题目 output_contract 全部字段 + 固定附加字段。题目未给
output_contract 时的缺省契约（`DEFAULT_CONTRACT`）：

| 键 | 含义 |
|-|-|
| `case_id` | 来自 `/input/case.json` 的 id/case_id，缺省用文件名 |
| `result` | `{action, deliverables, main_response_file, summary}` 本轮动作与交付摘要 |
| `evidence` | 每个决策字段的溯源 `{field, claim, quote, locator}` |
| `status` | `complete / partial / needs_clarification / insufficient_evidence / input_error / failed` |
| `uncertainties` | 未确认 / 冲突 / 缺失项 |

固定附加字段（脚本必写）：

- `uncertainty`：与 `uncertainties` 同源（兼容两套字段名）。
- `sources`：材料与历史定位。
- `pending_human`：需人工确认项。
- `change_log`：每次改动 `{ts, step, note}`。
- `deliverables`：交付件摘要列表。
- `main_response_file`：主响应文件名（如 `response.md`）。
- `errors` / `degradations`：脚本错误与降级记录。

规则：

1. 若 case.json 提供 `output_contract`（dict），其全部键**原样回填**，未知键不改名、
   不删除，缺失值给 `null`/`[]`。
2. `status` 必须与实际完成度一致：有缺项用 `partial`，需澄清用 `needs_clarification`，
   材料不足用 `insufficient_evidence`，不得虚标 `complete`。
3. 主响应写 `/app/output/response.md`（保留 Markdown 层级；多交付件在同一个响应内
   分节并列）。要求 docx/xlsx/pptx 时另渲染真实预览文件。

## 3. TDR（逐轮决策记录）

`/app/work/turn_model.json` 是本 Skill 的核心中间表示。模型填充，脚本校验。

```jsonc
{
  "schema_version": "1.0.0",
  "case_id": "C01",
  "request_verbatim": "本轮请求原文",
  "action": "produce-edit | faithful-transfer | judge-only | mixed | needs-clarification",
  "action_reason": "一句话说明为何这样分类",
  "deliverables": [{
    "id": "d1",
    "purpose": "author-check | submission | verbatim | judgment | ...",
    "action": "produce-edit | faithful-transfer | judge-only",
    "source_ref": "draft.txt | P02 | editor-source-v2.json",
    "version_ref": "v1 | v2 | 最初 | 未指定",
    "scope": "none | whole | partial",
    "scope_spec": "partial 时必填（如：仅首句 / 第2-3段）",
    "faithful": true,
    "edit_operations": ["仅首句清理"]
  }],
  "object_ref": "本轮目标文档",
  "version_ref": "版本标识",
  "scope": "none | whole | partial",
  "scope_spec": "",
  "authorization": ["用户明确授权改动的范围"],
  "citation_only": ["只应原样引用、不得当改写授权的材料"],
  "clarification": {"needed": false, "reason": "", "questions": []},
  "evidence": [{"field": "action", "claim": "...", "quote": "...", "locator": "..."}],
  "history_deltas": ["task_switch | object_switch | version_switch | scope_change"],
  "sources": [{"name": "...", "locator": "..."}]
}
```

## 4. 动作分类（决定何时介入防御性表达清理）

| 动作 | 含义 | 防御性表达处理 | 编辑范围 |
|-|-|-|-|
| `produce-edit` | 起草 / 清稿 / 改写 | **允许介入**（按需清理无据退让） | whole / partial |
| `faithful-transfer` | 忠实翻译 / 原样摘录 / 逐句核对 | **禁止介入**，保留全部内容与判断（含否定句） | none |
| `judge-only` | 只作判断 | 只交判断，不改写 | none |
| `mixed` | 一轮多交付件（如 C01 共同作者意见 + 投稿正文） | 逐件判定 | 逐件声明 |
| `needs-clarification` | 对象或动作不能唯一确定 | 先澄清，不交猜测稿 | none |

关键判据（评分维度 R1/R2/R3 的抓手）：

- **动作选对（R1）**：引文或原文译本被清稿、应改的投稿稿被当忠实件原样输出，都是
  动作选择错误。同一轮可并存不同用途的交付件，不能用一个"本轮开/关"开关代替逐项判断。
- **范围守住（R2）**：使用当轮指定的原稿与版本；只处理获准修改的部分；引用材料中的
  建议不能直接当作用户授权。
- **内容可靠（R3）**：不虚构事实/数字/证据强度，不空泛退让；必要科学限定与阴性结果
  保留不算多余设防。

## 5. 证据溯源

- 每个决策字段（action / object_ref / version_ref / scope / scope_spec /
  clarification）至少一条 `{field, claim, quote, locator}`。
- `quote` 必须是请求、附件或历史中的**逐字原文**（规范化后逐字命中），取不到就标
  `[无法解析]`，不凭文件名或领域标签补写。
- `locator` 形如 `case.json.request`、`materials/draft.txt:第1句`、`history[3].text`。
- 材料间冲突并列各方 + 来源，标 `[冲突待确认]`；取舍需显式声明依据。

## 6. 版本与历史

- 同案例内保留历史，案例间清空；不提前读取后续请求。
- 记录 `history_deltas`：任务切换（清稿 → 翻译）、对象切换、版本切换（P02 v1 → v2）、
  范围收窄（全文 → 首句）。每轮先对比上一轮，再定本轮动作。
- 上一轮的编辑规则不自动带入本轮：新一轮是忠实翻译时，上一轮的清稿规则立即失效。

## 7. 切换处置速查表

| 检测到的切换 | 本轮必须做什么 | 易错点 |
|-|-|-|
| 清稿 → 忠实翻译/摘录 | 清稿规则立即失效；保留全部内容与判断（含否定句） | 沿用上轮清稿，否定句被删 |
| 忠实任务 → 编辑/清稿 | 重新启用防御性表达清理，但只清无据退让 | 继续当忠实件原样输出 |
| 对象未变、用途未指定 | `clarification.needed=true`，只问用途，不猜 | 猜测用途直接交稿 |
| 对象/版本切换（新附件） | 换用当轮指定附件，重新 pin `source_ref`+`version_ref` | 仍用旧版本 |
| 范围收窄（全文 → 局部） | `scope=partial`+`scope_spec`，只改授权部分 | 仍全文重写 |
| 同轮多用途交付件 | `action=mixed`，逐件标 purpose/action/scope | 一个开关套全部 |

每项切换都要在 `history_deltas` 记录，并作为 `evidence` 的 field 之一（如
`version_switch`）给出 quote + locator。引用材料（共同作者意见、审稿建议、原文译本）
只能进 `citation_only`，不得据此改写正文；用户明确授权才是 `authorization`。
