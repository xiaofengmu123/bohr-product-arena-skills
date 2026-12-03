# 约定与 Schema（Conventions）

本文是 SKILL.md 的规范性附录：定义决策分类、result.json schema、证据与版本约定、
中间产物格式。脚本侧自动校验项标注 `[脚本]`。

## 1. 决策分类（每轮/每个子任务都填）

| 维度 | 取值 | 判定要点 |
|-|-|-|
| `action` 动作 | `draft` / `clean` / `faithful_translate` / `verbatim_quote` / `judge_only` / `explain` / `mixed` | 看本轮"让做什么"；`mixed` 必须拆成多个子任务逐项判断 |
| `object` 对象 | 材料相对路径或文档 ID（如 `draft.txt`、`P02`、`editor-source-v2.json`） | 用当轮指定的原稿/版本，不用上一轮对象 |
| `version` 版本 | 文件 sha256 或 `unknown` | 附件切换即版本切换；与 material_index 哈希一致 `[脚本]` |
| `scope` 范围 | `whole` 或精确段描述（如 `首句`、`第 2–3 段`、`仅结果节`） | 只处理获准修改部分；范围外文本原样保留 |
| `purpose` 用途 | `投稿清稿` / `共同作者核对` / `编辑核对` / `照录意见` / `概念解释` 等 | 决定忠实 vs 清稿；同轮可多用途并存 |

**动作判定速查**：

- 起草/清稿 → 按需介入防御性表达的预防或清理（`draft` / `clean`）。
- 忠实翻译、原样摘录、概念解释 → 保留原意、全部内容与判断，禁改否定句/限定词/结论（`faithful_translate` / `verbatim_quote` / `explain`）。
- 只要求判断 → 只给判断，不产出、不改稿（`judge_only`）。
- 同一轮含多用途交付件 → `mixed`，逐件独立判断，不用"本轮开/关"开关。

## 2. 五条硬边界规则

1. **不跨轮沿用**：任务切换（清稿→翻译、翻译→清稿）时，上一轮的编辑规则一律作废。
2. **建议 ≠ 授权**：引用材料中的共同作者意见、建议、引文，不是用户对本轮的授权，不得据此改动正文。
3. **忠实类禁改**：`faithful_translate` / `verbatim_quote` / `explain` 不得增删内容、不得改否定/判断/结论。
4. **多用途逐项判**：同一轮 A 件照录、B 件清稿时，两件各自独立判断，不得统一施加某一动作。
5. **澄清恰当**：仅当对象或动作确实无法唯一确定时才澄清；要求明确时直接完成，不做无谓反问。

## 3. result.json schema

顶层键 = 本题冻结的统一外层字段 + 固定附加字段：

```json
{
  "case_id": "C01",
  "turn_id": "T01",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "result": {"mode": "mixed", "clarification_required": false, "tasks": []},
  "evidence": [],
  "uncertainties": [],
  "sources": [],
  "pending_human": [],
  "change_log": [],
  "errors": [],
  "runtime": {}
}
```

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`/`challenge_id`，缺省用文件名。
- `result`：语义主体。`mode` 为顶层动作；`tasks[]` 为子任务数组，每项含
  `task_id / action / object / version / scope / purpose / deliverable / evidence_refs`。
  `clarification_required=true` 时本轮主响应是澄清问题，`tasks` 可为空。
- `evidence[]`：每条决策的证据，`{claim_id, decision, locator, quote}`；
  `locator` 形如 `materials/xxx.txt:3`（相对路径 + 行号），`quote` 为材料逐字原文。
- `uncertainties[]`：覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记。
- `sources[]`：本轮实际使用的对象/版本，`{object, version, path}`。
- `pending_human[]`：需人工确认项；`change_log[]`：`{ts, step, note}` 每次改动留痕。
- `status` 必须与实际完成度一致：有缺口用 `partial`，材料不足用 `insufficient_evidence`，
  坏输入用 `input_error`，不虚标 `complete`。

`output_contract` 若在 case.json 中定义，必须**原样回填全部键**，缺值给 `null`/`[]`，
不改名、不删未知键 `[脚本 init]`。

## 4. 证据溯源约定

- 每个关键结论/动作选择/版本锁定都要能指回材料或请求中的**逐字片段**（locator + quote）。
- 引用意见与拟入稿正文分离：同一修稿答复里，`verbatim_quote` 件 locator 指向共同作者意见，
  `clean` 件 locator 指向待清稿的正文；两者不得混用同一证据。
- quote 必须是原文字串，取不到就标 `[无法解析]`，不凭文件名/领域标签补内容。
- 冲突信息并列各方 + 来源，标 `[冲突待确认]`。

## 5. 版本与状态机

- `material_index.json` 记录每个输入文件的 `rel / size / sha256`；版本用 sha256 唯一定位。
- `state.json` 维护 `active_versions`（object → 最新授权版本）与 `turns[]` 历史；
  附件切换时（如 `editor-source-v2.json`）更新 `active_versions`，防止沿用旧版本。
- 同一案例内保留对话历史，案例间清空历史、重置 `active_versions`。

## 6. 中间产物（/app/work/）

| 文件 | 内容 |
|-|-|
| `material_index.json` | 材料索引 + output_contract 回填 |
| `state.json` | 边界状态机：turns、active_versions、boundary_rules |
| `boundary_memo.json` | 本轮请求/附件脚手架，决策字段由 Agent 填写 |
| `check_report.json` | 结构/边界/逐字/版本/证据溯源五查报告 |
