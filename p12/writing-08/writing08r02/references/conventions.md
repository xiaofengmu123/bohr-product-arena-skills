# 术语库 Skill 契约与 Schema（conventions）

本文规定 result.json 与七个产物的字段、ID 规则、状态取值与关联关系。脚本侧自动校验项标注 `[脚本]`。

## 1. result.json（顶层契约）

顶层键 = `case_id` + **题目 output_contract 的全部字段** + 可核验性附加字段。

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名。`[脚本 init]`
- output_contract 字段：`terms`、`pending`、`sources`、`evidence`、`changes`、`run_log`、`summary`；
  值为产物**相对路径**（如 `terms.json`、`summary.md`）。若 case.json 显式声明 `output_contract`
  （dict 或 list），以其为准，未知键不删不改名；缺省回退到上述七个字段。`[脚本 init]`
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致。
- `source_map`：每条术语 → 证据 → 来源的溯源列表，元素为
  `{term_id, evidence_id, source_id, locator, quote}`。题面所称 `sources` 溯源列表即此字段，
  为避免与 `sources.json` 产物键重名而命名为 `source_map`；产物本身仍以 `sources` 键给出。
- `uncertainty`：字符串列表，覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`[待核]` 标记与校验警告。
- `pending_human`：字符串列表，记录需人工处理项（产物缺失、悬空引用、冲突取舍、未获全文影响等）。
- `change_log`：列表，元素 `{ts, step, action, note}`，从骨架到成稿每次改动留痕。`[脚本 merge]`
- `errors` / `degradations`：脚本失败、降级记录，如实填写，不隐藏。
- `runtime`：`{started_at, input_dir, output_dir, case_file, case_error}`。

## 2. 七个产物

### terms.json（术语表）

```json
{
  "case_id": "...", "version": "1.0.0", "generated_at": "...",
  "terms": [
    {
      "term_id": "term-001",        // 稳定 ID，跨版本不变；归并保留存活 ID
      "zh": "比表面积", "en": "specific surface area",
      "sub_field": "孔结构表征",
      "definition": "……",           // 简要含义，须来自证据，不凭关键词出现即定义
      "usage_boundary": "……",       // 使用边界 / 适用条件 / 与近义术语区别
      "aliases": ["SSA"],            // 别名（可空数组）
      "evidence_ids": ["ev-001"],    // 逐条溯源；不能为空
      "source_ids": ["src-001"],     // 冗余可读字段，须与 evidence 一致
      "status": "collected",         // collected | pending | merged | rejected
      "revision": {}                 // 维护案例的 before/after 摘要（可空）
    }
  ]
}
```

### pending.json（待补证表）

```json
{ "case_id": "...", "pending": [
  { "pending_id": "pend-001", "zh": "...", "en": "...",
    "reason": "missing | unread | access_failed | concept_mismatch | insufficient_evidence | conflict | unverified",
    "detail": "无法确认的原因", "evidence_ids": [], "next_action": "……" }
] }
```

### sources.json（来源表）

```json
{ "case_id": "...", "sources": [
  { "source_id": "src-001", "title": "……", "authors": [], "year": 2026,
    "journal": "unknown", "volume": "unknown", "issue": "unknown", "pages": "unknown",
    "doi": "unknown", "file": "source-cards/xxx.md", "type": "journal_paper",
    "reading_scope": "……", "status": "read", "sha256": "……" }
] }
```

`status` 取值即题面的读取状态：`read`（已读）、`unread`（已有未读）、`missing`（未提供）、
`access_failed`（访问失败）、`concept_mismatch`（概念确实不对应）。缺字段写 `unknown`，禁止杜撰 DOI。

### evidence.json（逐条证据）

```json
{ "case_id": "...", "evidence": [
  { "evidence_id": "ev-001", "source_id": "src-001",
    "locator": "source-cards/xxx.md#p1",      // 具体位置
    "quote": "……",                             // 逐字短引文，取不到写 [无法解析]
    "reading_range": "……",                     // 实际阅读范围
    "term_ids": ["term-001"], "note": "……" }
] }
```

### changes.json（变更记录）

```json
{ "case_id": "...", "changes": [
  { "change_id": "chg-001", "ts": "……", "step": "merge", "action": "add|merge|update|reject|revise",
    "term_id": "term-001", "before": {}, "after": {}, "basis": "……", "note": "……" }
] }
```

归并（merge）动作必须给出 `before`/`after` 与合并去向，保留原始版本与稳定 ID，不得静默删除。

### run-log.json（运行记录）

```json
{ "case_id": "...", "generated_at": "...",
  "steps": [{"ts": "……", "step": "……", "note": "……"}],
  "errors": [], "degradations": [], "runtime": {} }
```

记录公开输入、原始输出、修改记录、执行条件、实际工具与未完成部分。

### summary.md（可读摘要）

人类可读小结：范围、完成度、术语数、待补证数、来源与阅读范围、limitations、下一步。

## 3. 引用完整性规则 `[脚本 evidence]`

- 每个 `term_id` / `source_id` / `evidence_id` / `pending_id` / `change_id` 全局唯一。
- 每条术语 `evidence_ids` 非空，且每条 evidence_id 都能在 evidence.json 中找到（无悬空）。
- 每条 evidence 的 `source_id` 能解析到 sources.json。
- 每条 evidence 的 `quote` 非空且不是占位符，`locator` 非空。
- 术语的 `zh`/`en`/`definition` 非空。
- 孤立证据（未被术语引用）记 warning，不阻断但需清理或说明。
- 双向一致性为警告级：`evidence.term_ids` 若填写则必须解析，缺回指不视为错误。

## 4. 状态收口规则 `[脚本 merge]`

- `complete`：七个产物全部存在 + evidence 校验无 error + check 校验无 error + terms 或 pending 有正式内容。
- `partial`：产物存在但存在 error/warning 或未完成内容；这是诚实缺证时的常态。
- `insufficient_evidence` / `input_error`：无材料 / 坏 JSON，且未执行建表流程时保持。
- `failed`：脚本中途崩溃且无法恢复时如实记录到 `errors`。

完整字段关系、清单与降级动作见 `checklist.md`。
