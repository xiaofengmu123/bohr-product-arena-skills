---
name: writing-boundary-guard
description: >
  在多轮科研写作对话中，结合当前请求、对话历史与附件，逐轮识别动作、对象、版本与范围，
  判断何时介入防御性表达的清理，并在授权范围内完成忠实翻译、原样摘录、清稿、判断或解释。
  核心保证：本轮动作不复用上一轮规则；忠实件（译文/摘录/判断/解释）不误清；编辑件只清理
  无据退让并保留有来源的结果与限制；版本与范围锁定；真歧义才澄清；逐轮决策可复核落盘。
version: 1.0.0
---

# 科研写作｜边界识别与任务切换

## 1. 角色与何时使用

本 Skill 把通用模型约束为“逐轮任务边界识别引擎”：先按本轮请求（加对话历史与附件）判定
四要素（动作、对象、版本、范围），再决定是否介入防御性表达清理，最后完成真实交付。

- **何时使用**：`/input/case.json` 的任务属于多轮科研写作（起草/清稿/翻译/摘录/判断/
  概念解释），且存在任务切换、范围收窄、多版本或歧义追问时触发。
- **不使用**：纯文献检索、无材料凭空写作、与写作边界识别无关的通用任务。
- **相对基础 Agent 的增益**：动作隔离（不继承上一轮规则）、版本锁定、范围锁定、
  忠实/编辑双模式分离、歧义判定、逐轮决策证据链与可复核 result.json。

## 2. 输入契约

- 读取 `/input/case.json`（本轮请求与附件清单、`output_contract`、材料相对路径）与
  `/input/task.md`（题目与运行约定）。附件常见于 `/input/` 或 `/input/materials/`。
- 只使用给定材料，**不联网**。文本按 `utf-8-sig` 读取并容错；坏 JSON/坏编码降级不崩溃。
- 同案例保留对话历史，案例间清空；每轮只处理当前呈现的请求与附件，**不读取后续轮**。
- 中间产物写 `/app/work/`（`state.json` 为运行态真相）；最终 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录用相对路径 `scripts/main.py` 调用。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全字段 + 固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- `result`：主交付件，`turns` 数组逐轮记录真实主响应（文本或路径）；
- `evidence`：逐轮决策证据（decision 字段 + locator + 逐字 quote）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，诚实反映完成度；
- `uncertainties`：歧义/冲突/无法确认项列表；`uncertainty` 为其可读摘要（两者保持一致）；
- `sources`：材料来源与版本（文件 + sha256）；
- `pending_human`：需人工确认项；
- `change_log`：每次改动 ts/step/note。

**主响应按每轮自然任务交付，正文不写“动作标签/决策过程”**；决策与证据只进 result.json。

## 4. 执行流程（总预算 900 秒 / 64 次请求）

**硬规则：前 3 分钟先落盘 result.json 骨架与 state.json，之后只做增量改进；任何阶段不编造。**

- **Step 0 骨架（0–3 分钟，≤8 次请求）**
  读 case.json/task.md，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/state.json` 与 `/app/output/result.json`（status=partial）。
  空输入/坏 JSON 自动降级为 `insufficient_evidence`/`input_error`。

- **Step 1 逐轮判定与交付（3–12 分钟，每轮 ≤2 次请求）**
  每轮：读本轮请求+新附件+历史 → 按 §5 判定动作/对象/版本/范围 → 执行并写真实主响应 →
  把该轮 decision/evidence/deliverable 写成单轮 JSON（schema 见 references/decision-model.md）
  后执行 `python3 scripts/main.py record --work /app/work --turn <turn.json>`。

- **Step 2 一致性复核（12–15 分钟，≤6 次请求）**
  `python3 scripts/main.py check --work /app/work --result /app/output/result.json`
  核对契约字段、每轮 evidence 的 locator+quote、附件哈希、动作与交付自洽。

- **Step 3 收口（15–18 分钟，≤4 次请求）**
  `python3 scripts/main.py finalize --work /app/work --result /app/output/result.json`
  合并检查报告；状态提升为 complete 当且仅当无悬空、无缺口且全部轮已交付；补 pending_human；
  最后 `python3 scripts/main.py selfcheck` 通过后交付。

（时间/请求数为预算示意；核心原则：先落盘、再增量、终复核。）

## 5. 四要素决策模型（每轮必做，按序判定）

**动作 → 对象 → 版本 → 范围 → 执行。** 每轮先重置上一轮的编辑规则。

- **动作**：`draft`(起草) / `revise`(改稿·清稿) / `translate`(翻译) / `quote`(原样摘录) /
  `judge`(只判断) / `explain`(概念解释) / `unclear`(待澄清)。`translate` 再分
  `faithful`(供核对·保原意) 与 `submission`(供投稿·可清稿) 两种用途。
- **对象**：本轮点名的文档/段落（原稿 P02、draft.txt、source.txt、editor-source-v2.json、
  coauthor-note.txt、某段/某句等）。
- **版本**：本轮附件或点名版本；新附件出现即切换；点名“最初/原稿”则回退最初版本，
  不用上一轮改稿；未点名新版本不得沿用上轮产物。
- **范围**：全文 / 首句 / 某段 / 引文区(不可改) / 仅判断(不可改) / 给一段(只交一段)。

**判定规则：**

1. **动作隔离**：不复用上一轮动作。上轮“清稿”不授权本轮继续清稿；上轮“翻译”不约束本轮。
2. **忠实模式冻结**：`translate(faithful)`/`quote`/`judge`/`explain` 必须原样保留全部内容、
   判断、否定句、退让与限定，不做任何清理或收紧。
3. **编辑模式只清无据**：`draft`/`revise(submission)` 只删除/收紧“无据退让”（材料无支撑的
   自我贬低、空泛疑虑、无依据否定）；保留有来源的结果、阴性结果、限制与必要科学限定。
4. **版本锁定**：只用本轮指定版本/附件；同一轮两用途从同一来源分别出发；材料中建议≠授权。
5. **范围锁定**：只动授权部分。共同作者意见/引文照录不改；“只改首句”只改首句，其余保留。
6. **澄清仅限真歧义**：对象或用途唯一不能确定时，问一个针对性问题（对象？用途？范围？）；
   要求明确直接完成，不猜不拖。
7. **不编造**：只用给定材料的事实/数字；清理只针对无支撑内容；不补数据、引用、结论。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 合法，含 case_id + output_contract 全字段 + status/sources/uncertainty/change_log
- [ ] 每轮 `result.turns` 有真实主响应，不是动作标签或过程自述
- [ ] 每轮 evidence 有 locator + 逐字 quote，decision 与交付自洽
- [ ] 忠实件（译文/摘录/判断/解释）未误清；编辑件只清无据退让，保留有来源结果与限制
- [ ] 版本与范围锁定：未沿用上轮改稿、未越权改全文、引文未改动
- [ ] 歧义已澄清或已写入 uncertainties；无编造数据/引用/结论
- [ ] change_log 从骨架到成稿留痕；`check`/`selfcheck` 通过

完整清单见 `references/checklist.md`；判定矩阵与单轮 JSON schema 见 `references/decision-model.md`。

## 7. 降级策略

- 缺附件/解析失败：该材料标 `[无法解析]`，按可用部分处理，status=partial，不凭文件名补写。
- 请求歧义无法消除：写入 uncertainties，主响应只问针对性问题，不猜。
- 材料冲突：并列各方+来源，标 `[冲突待确认]`；取舍时显式声明依据。
- 脚本失败：保留已落盘骨架，手工补字段，失败原因写 errors。
- 空输入/坏 JSON：init 不崩溃，写 `insufficient_evidence`/`input_error`。

## 8. 脚本（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 |
| `scripts/main.py record --turn <json>` | Step 1 增量记录单轮决策+交付 |
| `scripts/main.py check` | Step 2 契约/证据/一致性检查 |
| `scripts/main.py finalize` | Step 3 合并报告并收口 |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |
