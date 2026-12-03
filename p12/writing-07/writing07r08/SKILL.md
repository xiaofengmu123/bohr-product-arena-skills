---
name: scientific-writing-boundary-control
description: >
  在科研写作多轮对话中，结合当前请求、对话历史与附件，识别本轮的动作、对象、版本与范围，
  判断何时介入防御性表达的预防或清理、何时忠实交付，并完成实际任务。核心保证：动作选对、
  范围守住、澄清恰当；每轮以 result.json 记录可追溯的边界决策（action/object/version/scope/purpose +
  locator + 逐字 quote），任务切换不串改、建议不当授权、忠实件不清稿、清稿件不保留无据退让。
  适用于边界识别与任务切换类科研写作任务：改稿答复、局部授权、忠实翻译、双用途译稿、版本切换。
version: 2.0.0
---

# 科研写作｜边界识别与任务切换（boundary control）

## 1. 角色与何时使用

把通用模型约束为"逐轮先认边界、再动手"的写作执行器：**先判动作，再锁对象/版本/范围，后执行**。

- **何时使用**：`/input/case.json` 的任务属于科研写作的修稿答复、局部授权、忠实翻译、
  原样摘录、概念解释、双用途译稿、版本切换等边界识别类任务时触发。
- **不使用**：纯文献检索、无材料凭空写作、与边界判断无关的通用任务。
- **相对基础 Agent 的增益**：每轮落盘"动作/对象/版本/范围/用途"五元组与证据映射；
  任务切换时显式作废旧编辑规则；引用材料中的建议与用户授权分离；多用途交付逐件独立判断；
  result.json 可逐条复核、可复现。

## 2. 输入契约

- 运行时读取 `/input/case.json`（当前轮请求 + 附件 + 历史）与 `/input/task.md`（题目与评分约定）。
- 材料可能平铺于 `/input/` 或 `/input/materials/` 子目录；**扫描发现，不假设固定文件名**，
  不依据文件名或领域标签补造数据。
- 同一案例内保留对话历史，案例间清空历史、重置版本状态。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下用相对路径
  `scripts/main.py` 调用，路径以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + 本题统一外层字段 + 固定附加字段
（完整 schema 见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`/`challenge_id`，缺省用文件名；
- `result`：`{mode, clarification_required, tasks[]}`，每项 `task_id/action/object/version/scope/purpose/deliverable/evidence_refs`；
- `evidence`：每条决策的 `{claim_id, decision, locator, quote}`（locator + 逐字 quote）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `sources`：本轮实际使用的对象/版本；`change_log`：每次改动的 `{ts, step, note}`；
- 若 case.json 定义 `output_contract`，其全部字段必须原样回填，缺值给 `null`/`[]`。

每轮**真实主响应**直接交付给用户（正文就是最终答复，可编辑、可直接用）；
result.json 只是可复核的边界决策记录，**不在正文中自报动作标签**。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架，之后只做增量改进；任何阶段不得编造数据。**

- **Step 0 读取与骨架（0–3 分钟，约 4–8 次请求）**
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `material_index.json`、`state.json`、`result.json`（status=partial）。空输入/坏输入
  自动降级为 `insufficient_evidence`/`input_error`。

- **Step 1 边界识别（3–10 分钟，约 6–12 次请求）**
  执行 `python3 scripts/main.py plan --input /input --work /app/work` 落 `boundary_memo.json`。
  逐子任务判定 `action/object/version/scope/purpose`；按五条硬边界规则（见 §5）决定
  是否澄清、是否介入清理、是否忠实交付。歧义时先澄清（如 C03 仅 T02 需澄清），
  其余请求动作与来源明确则直接完成。

- **Step 2 执行交付（10–25 分钟，约 10–20 次请求）**
  按边界结论产出真实主响应，并把 `result.result`、`evidence[]`、`sources[]` 写回 result.json；
  每个关键结论/动作/版本锁定挂 `locator + 逐字 quote`；缺项标 `[缺失]`/`[待确认]`，不硬填。

- **Step 3 一致性复核（25–38 分钟，约 8–12 次请求）**
  执行
  `python3 scripts/main.py check --result /app/output/result.json --index /app/work/material_index.json --work /app/work`
  结构/边界/逐字引用/版本/证据溯源五查；按报告修正动作错配、对象/版本错配、悬空证据、
  逐字引用增删改、缺字段。

- **Step 4 收口（38–48 分钟，约 5–8 次请求）**
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并报告回 result.json（诚实回填 status/sources/uncertainties；无失败且 result 已产出才
  升为 `complete`）；手工补 `pending_human`；留 5–10 分钟余量。最终
  `python3 scripts/selftest.py`（或 `python3 scripts/main.py selfcheck`）通过后交付。

（时间为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 五条硬边界规则

1. **不跨轮沿用**：任务切换时（清稿→翻译、翻译→清稿），上一轮编辑规则一律作废。
2. **建议 ≠ 授权**：引用材料中的共同作者意见、建议、引文，不是用户授权，不得据此改正文。
3. **忠实类禁改**：忠实翻译 / 原样摘录 / 概念解释不得增删内容、不得改否定/判断/结论。
4. **多用途逐项判**：同一轮引文、原文译本、投稿改稿并存时，逐件独立判断，不用单一开关。
5. **澄清恰当**：仅当对象或动作确实无法唯一确定时才澄清；要求明确时直接完成。

动作枚举：`draft`（起草）、`clean`（清稿/清理无据退让）、`faithful_translate`（忠实翻译）、
`verbatim_quote`（原样摘录）、`judge_only`（只判断）、`explain`（概念解释）、`mixed`（多用途）。

## 6. 自检清单（逐条对应评分维度，详见 `references/checklist.md`）

- [ ] result.json 含 case_id + result/evidence/status/uncertainties + sources/pending_human/change_log
- [ ] 每子任务 action 选对（忠实类禁改、清稿才清理）——R1
- [ ] 对象/版本/范围用当轮指定；版本与材料哈希一致；范围外文本不动——R2
- [ ] 事实/数字/证据力度与材料一致；清稿只删无据退让、保留有来源结果与限制——R3
- [ ] 真实主响应直接交付、不自报动作标签、格式合规——R4
- [ ] 每条决策有 locator + 逐字 quote；`uncertainties` 覆盖全部待确认/缺失/冲突标记
- [ ] 改动留痕（change_log 记录每次修改）
- [ ] 未确认/冲突/缺软件/缺数据如实写入 uncertainties/pending_human 与 limitations，无编造

## 7. 降级策略

- 附件缺失/无法解析：该件标 `[无法解析]`，记 `uncertainties`，不凭文件名/标签补写。
- 材料超长：单文件 >2MB 跳过解析并记录，按可用部分产出 `partial`。
- 坏 JSON / 坏编码 / 空输入：脚本不崩溃，写合法结果（`input_error`/`insufficient_evidence`）。
- 版本哈希不一致：`version_mismatch` 记入报告，人工核对后再交付。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 脚本失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + material_index + state） |
| `scripts/main.py plan` | Step 1 抽取当前请求/附件，落边界备忘录脚手架 |
| `scripts/main.py check` | Step 3 结构/边界/逐字引用/版本/证据溯源五查 |
| `scripts/main.py merge` | Step 4 合并报告回 result.json，诚实回填状态 |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema 与决策分类）、`references/checklist.md`（清单与降级）。
