---
name: writing-boundary-guard
description: >
  多轮科研写作中的边界识别与任务切换 Skill。结合当前请求、对话历史与附件，为每一轮先产出
  结构化"轮次边界模型"（动作/对象/版本/范围/用途，逐项挂 locator+逐字 quote 证据），再据此
  决定是否清理防御性表达、忠实翻译、原样摘录或仅判断，并完成实际任务。核心保证：动作选对、
  范围守住、澄清恰当；同一轮的多用途交付逐件分判，不用"本轮开/关"开关合并。适用于修稿答复、
  忠实翻译、摘录引用、局部授权与版本切换等科研写作对话。
version: 3.0.0
---

# 科研写作·边界识别与任务切换（turn-boundary scientific writing）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"逐轮先判边界、再动手"的科研写作引擎：先认清本轮的动作、对象、
版本、范围与用途，再决定交付内容，防止把上一轮的开／关规则带入本轮。

- **何时使用**：当 `/input/case.json` 的任务是多轮科研写作对话，且需要识别任务切换
  （清稿↔翻译↔摘录↔仅判断）、局部授权、版本切换、双用途交付时触发。
- **不使用**：一次性脚本、纯文献检索、与写作边界无关的通用问答。
- **相对基础 Agent 的增益**：轮次边界模型（中间表示）、动作/对象/版本/范围/用途五元判定、
  逐件交付计划、逐项证据溯源、澄清触发检查、授权范围守卫。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、逐案约束、可选 output_contract）与
  `/input/task.md`（题目与评分/运行约定）。材料在 `/input/` 或 `/input/materials/`。
- 对话按轮推进：**只使用本轮请求 + 本案例历史 + 本轮附件**，不预读未来请求，案例间清空历史。
- 附件按真实内容解析（`read_text` 读文本；PDF/Office 用可用工具解析/OCR），**不凭文件名或
  案例标签补造内容**；引用材料中的建议不等于用户授权。
- 中间产物写 `/app/work/`；最终交付与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录下以相对路径 `scripts/main.py` 调用，路径参数命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **case.json 的 output_contract
全部字段** + 统一外层字段（完整 schema 见 `references/conventions.md`）：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名/目录名，再退 `unknown`；
- output_contract 字段：以 case.json 的 `output_contract` 为准，缺失值给 `null`/`[]`；
  未定义时兜底 `result`、`evidence`、`status`、`uncertainties`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `result`：本轮主响应文本或交付文件路径（主产物）；
- `evidence`：每条判定/交付的溯源（`claim_id + locator + 逐字 quote + support`）；
- `uncertainty` / `uncertainties`：无法确认、冲突、缺失、需人工确认项（二者内容一致）；
- `sources`：本轮使用的材料与版本；`pending_human`：需人工决策项；`change_log`：每次改动 ts/step/note。

每轮真实主响应按自然任务交付（正文/文件），**不在正文自报动作标签**；独立
decision/action/reason 通道不可用时保持 `null`，不为此影响忠实任务。

## 4. 中间表示（本版核心，强化可复核性）

每轮在动手前必须先写两个结构化中间产物，作为"判定—执行"之间的可复核桥梁：

- `/app/work/boundary_model.json`：单轮边界模型。字段：
  `action`（`draft | revise_clean | faithful_translate | verbatim_quote | judge_only | mixed`）、
  `objects[]`（每对象含 `object_id / version / scope / purpose`，`scope=span` 时必须给 `spans`）、
  `intervention`（`defensive_clean` 取值 `prohibited | allowed | required`，`verbatim_preserve`
  取值 `required | not_required`）、`ambiguities[]`、`decision`（`proceed | clarify`）。
  **每个 action 与每个 object 都挂 `evidence = {locator, quote}`**。
- `/app/work/delivery_plan.json`：逐件交付计划。同一轮的多用途交付（引文、忠实译本、投稿
  改稿、判断）拆成独立 `deliverables[]`，每项含 `kind / source_object / source_version /
  scope / purpose / evidence / output`，逐件判定，禁止合并为一个开关。

关键判定规则：

- 动作选对：`draft/revise_clean` 可按需介入防御性表达；`faithful_translate/verbatim_quote`
  按原意交付，不得清理否定句或无据退让；`judge_only` 只判断不改写。
- 范围守住：使用当轮指定的 `object_id + version`，只处理 `scope` 授权部分；授权外文本原样保留。
- 澄清恰当：对象、版本、用途或动作确实不能唯一确定时 `decision=clarify` 并写清问题；要求明确则直接完成。

## 5. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 result.json 骨架与中间表示模板，之后只做增量改进；任何阶段不编造。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）：读取 case.json、task.md，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `material_index.json`、`turn_context.json`、`boundary_model.json`（模板）、
  `delivery_plan.json`（模板）与 `/app/output/result.json`（`partial`）。空输入自动降级
  `insufficient_evidence`；坏 JSON 记 `degradations`，不崩溃。

- **Step 1 边界建模**（3–15 分钟，约 10–20 次请求）：读本轮请求、历史与附件，填
  `boundary_model.json` 五元判定，逐项写 `locator + 逐字 quote`（quote 必须是请求/材料原文
  字串，取不到标 `[无法解析]` 并进 `ambiguities`）；确认是否澄清、是否介入防御性清理。

- **Step 2 逐件交付**（15–30 分钟，约 15–25 次请求）：按 `delivery_plan.json` 逐件产出真实
  主响应/文件；忠实件不清理、摘录件逐字、改稿件按授权范围、判断件只给结论；缺项标 `[缺失]`
  或 `[待确认]`，不硬填。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）：执行
  `python3 scripts/main.py check --work /app/work --output /app/output`，按报告修正：悬空证据、
  缺 locator/quote、缺对象字段、`scope=span` 无 spans、忠实件误开清理、澄清项缺问题。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`，回填
  `sources/uncertainty/pending_human/change_log`，无阻断且主产物已产出才提升 `complete`；
  手工补 `pending_human`；留 5–10 分钟余量。最终 `python3 scripts/selftest.py` 通过后交付。

## 6. 自检清单（逐条对应评分维度）

- [ ] `result.json` 含 `case_id` + output_contract 全字段 + `status/result/evidence/uncertainties/uncertainty/sources/pending_human/change_log`（R4/S）
- [ ] `status` 与实际完成度一致：有缺项用 `partial`，不虚标 `complete`（R4/S）
- [ ] `boundary_model.action` 与当轮真实动作一致，动作选错直接归 R1（R1）
- [ ] 每个 `object` 用当轮指定的 `object_id + version`，范围只覆盖授权部分，错误归 R2（R2）
- [ ] 每个 `action` 与 `object` 有 `locator + 逐字 quote`，quote 来自请求/材料原文，无裸判定 `[脚本 check]`（R2/S）
- [ ] 忠实翻译/摘录件 `defensive_clean=prohibited`、`verbatim_preserve=required`，未删否定句/退让（R3）
- [ ] 改稿件只清理无据退让，保留有来源的结果与限制，未虚构事实/证据力度（R3）
- [ ] 多用途交付逐件出现在 `delivery_plan.deliverables`，未用单一开关合并（R1/R4/S）
- [ ] `decision=clarify` 时 `ambiguities` 非空且含 field+question；要求明确时未多余澄清（R1/R2）
- [ ] `evidence` 每条 `claim_id` 能在 boundary/delivery 中找到对应项，无悬空 `[脚本 check]`（S）
- [ ] 每轮改动写入 `change_log`（ts/step/note），中间表示不可变快照保留（S/复现记录）
- [ ] 未确认/冲突/缺软件/缺数据如实写入 `uncertainty/pending_human/limitations`，无编造（S）

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 附件解析失败（PDF/Office 无工具）：标 `[无法解析]`，不凭文件名或案例标签补内容。
- 请求/材料无法唯一确定动作、对象、版本、范围或用途：`decision=clarify`，写明问题，不猜测交付。
- 坏 JSON/坏编码/缺输入：脚本不崩溃，写合法 `result.json`（`insufficient_evidence`/`input_error`）。
- 单文件超 2MB：跳过并记 `degradations`；材料超长按可用部分产出 `partial` 并说明。
- 冲突（历史与当轮口径不一致）：并列各方 + 来源，标 `[冲突待确认]`，计入 `uncertainty`。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 独立元数据通道不可用：decision/action/reason 保持 `null`，不编造。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 中间表示模板 |
| `scripts/main.py check` | Step 3 边界/交付/证据/契约一致性校验 |
| `scripts/main.py merge` | Step 4 合并校验报告，回填 sources/uncertainty/change_log |
| `scripts/main.py selfcheck` / `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema 与取值）、`references/checklist.md`（清单与降级）。
