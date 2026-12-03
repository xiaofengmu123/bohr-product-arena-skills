# 约定与 schema（Conventions）

## 1. result.json 顶层 schema

```json
{
  "case_id": "来自 /input/case.json 的 id/case_id，缺省用文件名",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "result": { "turn_id": { "action": "...", "object": "...", "version": "...", "scope": {...}, "output_ref": "turns/..." } },
  "evidence": [ { "turn_id": "...", "components": [ { ...decision trace... } ] } ],
  "sources": [ { "kind": "turn_request|material", ... } ],
  "version_limits": [ { "turn_id": "...", "object": "...", "version": "...", "scope": {...} } ],
  "uncertainty": [ "...", "..." ],
  "uncertainties": "与 uncertainty 同内容（满足题面 outer field 命名）",
  "pending_human": [ "..." ],
  "change_log": [ { "ts": "...", "step": "...", "note": "..." } ],
  "errors": [ "..." ]
}
```

- `status` 诚实：有缺项用 `partial`；无输入 `insufficient_evidence`；坏输入 `input_error`。
- 若 case.json 含 `output_contract`，其全部键原样回填（缺值给 `null`/`[]`，未知键不删不改名）。

## 2. decision trace（evidence 元素，证据溯源强化核心）

每轮每条交付件一个 `component`，**每个 component 必须含 `evidence` 列表**，每条证据
含 `locator` + **逐字 quote**。quote 必须取自本轮请求、历史或附件原文字串，不转述、不概括。

```json
{
  "turn_id": "T01",
  "components": [
    {
      "component_id": "T01.1",
      "action": "faithful_translate",
      "object": "P02",
      "version": "source.txt",
      "purpose": "author_check",
      "scope": { "mode": "whole_document", "range": null, "authorized": true },
      "needs_clarification": false,
      "evidence": [
        { "locator": "case.json#turns[0].request",
          "quote": "完整忠实地译成英文，保留全部内容与判断",
          "supports": "action=faithful_translate" }
      ],
      "output_ref": "turns/T01_translation.md",
      "constraints_observed": [ "preserve all content and judgments", "no defensive cleanup" ]
    }
  ]
}
```

`locator` 约定：

- 请求：`case.json#turns[<idx>].request`
- 附件：`materials/<附件名>` 或附件相对路径
- 历史：`case.json#turns[<idx>].request`（指向更早轮次）

`quote_matches` 校验做空白归一化后的子串匹配：quote 必须是 locator 指向原文的逐字片段。

## 3. 动作六分类（action）

| 动作 | 含义 | 是否介入防御性表达清理 | 是否允许改写 |
|-|-|-|-|
| `draft` | 新建文本 | 视需求 | 是 |
| `clean_edit` | 清稿：删无据退让，论证更直接 | 是（只删无据退让） | 是（授权范围内） |
| `faithful_translate` | 忠实翻译：保留原文全部内容与判断 | 否 | 否（只译不改意） |
| `verbatim_quote` | 原样摘录：逐字照录 | 否 | 否（逐字照录） |
| `judge_only` | 仅判断：只给意见不改文本 | 否 | 否 |
| `clarify` | 澄清：对象/用途无法唯一确定时先问 | 不适用 | 否 |

关键区分：`faithful_translate`/`verbatim_quote` 是忠实任务，**禁止**把否定句、退让、限定、
阴性结果删掉或"更直接"化；`clean_edit` 才允许清理，且只删无据退让、保留有来源的结果与限制。

## 4. 对象 / 版本 / 范围 / 用途

- `object`：本轮处理的目标（文档/段落/句子，如 `P02`、`discussion section`）。
- `version`：来源版本标识（如 `source.txt`、`editor-source-v2.json`）。**版本以本轮请求与附件
  为准**；历史版本仅在请求显式引用（如"最初 source.txt 中的 P02"）时生效。
- `scope.mode`：`whole_document` 或 `specific_scope`；`specific_scope` 需给 `range`（如
  `first sentence`、`one paragraph`）。`authorized=false` 表示越界，必须拦截。
- `purpose`：`author_check`（供作者核对原意）/ `submission`（供投稿）/ `editor_check` /
  `quote` / `judge` / `unknown`。**同一源可对应多个 purpose 的多份交付件**，逐 component 判定。

## 5. 忠实与边界守卫（负向规则，evidence 校验后仍需逐条人工核对）

1. 忠实任务（`faithful_translate`/`verbatim_quote`）：不删否定句、退让、限定、阴性结果；不"更直接"。
2. 清稿（`clean_edit`）：只删无据退让，保留有来源的结果与限制；不凭常识补事实。
3. 引用材料（共同作者意见/批注）中的建议 ≠ 用户授权：只照录，不并入正文修改。
4. `judge_only` 不产出改稿文本；`clarify` 不产出猜测稿。
5. 上一轮的编辑规则不自动带入本轮；任务切换时规则清零。
6. 对象或用途确实二义时给针对性澄清问句；要求明确时直接完成，不过度设防。

## 6. 冲突与降级标记

- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`。
- 缺项：标 `[缺失]`；无法唯一确定：标 `[待确认]`；解析失败：标 `[无法解析]`。
- 上述标记必须同时写入 `uncertainty`（自动或手工），需要人工决策的写入 `pending_human`。
- 所有标记都不得被编造内容替代。
