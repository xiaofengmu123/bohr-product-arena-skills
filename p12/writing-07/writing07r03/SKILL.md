---
name: writing-task-boundary
description: >
  在多轮科研写作对话中识别本轮任务边界并守住边界：每轮先判动作（起草/清稿/忠实翻译/
  原样摘录/仅判断/解释）、对象与版本、授权范围，防止把上一轮清稿规则带入忠实任务、
  防止用错源版本、防止越界改写；歧义时先澄清，要求明确时直接完成；同一轮引文/译本/
  改稿逐项判断，不设全局开关。产出可逐项复核的 decision/action/reason + evidence
  （locator + 逐字 quote）并写 /app/output/result.json。适用修稿答复与局部授权、
  忠实任务控制、双用途译稿与版本切换等场景。
version: 2.0.0
---

# 科研写作·边界识别与任务切换

## 1. 角色与何时使用

把宿主 Agent 约束为"先认清本轮任务、再动笔"的写作执行器。每轮动作选对、范围守住、
澄清恰当，是本题 R1/R2 的主得分点。

- **何时使用**：`/input/case.json` 的任务属于多轮科研写作（修稿答复、局部授权、忠实翻译、
  原样摘录、版本切换、仅判断/解释）时触发。
- **不使用**：纯文献检索、无材料凭空长文写作、与写作边界无关的通用问答。
- **相对基础 Agent 的增益**：受控动作词表、轮次级决策记录、对象/版本/范围三元组、
  逐项判断（引文/译本/改稿并存）、确定性校验与自检。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务、`output_contract`、轮次/材料清单）与 `/input/task.md`
  （题目与评分/运行约定）；材料在 `/input/materials/`。只使用给定材料，不联网。
- 文本按 `utf-8-sig → utf-8 → gb18030` 容错读取；坏 JSON/坏编码只记录不崩溃；单文件 >2MB
  跳过并记 `degradations`。
- 中间产物写 `/app/work/`；最终交付件与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下用相对路径
  `scripts/main.py` 调用，路径以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + `output_contract` 全部字段 +
固定附加字段。完整 schema 见 `references/conventions.md`。

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- `result.decisions`：每轮一条决策（`turn_id`、`action`、`object{document,version}`、
  `scope`、`needs_clarification`、`clarification`、`reason`、`deliverable_ref`）；
- `evidence`：每条判断的 `locator` + 逐字 `quote`；
- `sources` / `uncertainties`（含别名 `uncertainty`）/ `pending_human` / `change_log` /
  `deliverable(s)` / `version_limits` / `errors` / `degradations`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致。

每轮真实主响应作为可编辑文本写 `/app/output/`（如 `T01.md`），并用 `deliverable_ref` 引用；
纯文本主响应保留首次完成版本，不以后写同名文件替换历史。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与轮次索引，之后只做增量改进；任何阶段
不得编造请求、附件内容或版本信息。**

- **Step 0 骨架（0–3 分钟，约 4–8 次请求）**：读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `work/turn_context.json`、`work/material_index.json`、`work/contract_meta.json` 与
  `output/result.json`（status=partial）。空输入自动降级 `insufficient_evidence`。
- **Step 1 逐轮判断（3–30 分钟，约 20–35 次请求）**：执行 `python3 scripts/main.py turns`
  读规范化轮次表；逐轮按第 5 节判定动作/对象/版本/范围，产出真实主响应与 `deliverable_ref`，
  把决策写入 `result.decisions`，证据写入 `evidence`（locator + 逐字 quote）。
- **Step 2 一致性复核（30–40 分钟，约 8–12 次请求）**：执行
  `python3 scripts/main.py check --result /app/output/result.json --work /app/work --write`
  按报告修正：动作不在词表、对象缺失、轮次未覆盖、证据无 locator/quote、交付件缺文件。
- **Step 3 收口（40–50 分钟，约 5–8 次请求）**：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并复核报告、回填 `uncertainties`/`change_log`，仅当无失败、无阻断待人工、轮次全覆盖且
  交付件已产出时把 status 提升为 `complete`；手工补 `pending_human`，留 5–10 分钟余量。
  最终 `python3 scripts/selftest.py` 通过后交付。

（时间/请求数为预算示意；核心是"先落盘、再逐轮、终复核、保确定性"。）

## 5. 核心决策规则（每轮五问）

1. **动作是什么**：只看本轮请求 + 本轮附件 + 同例历史，重判动作，不沿用上一轮。落在受控词表
   `draft/revise/clean/faithful_translate/quote_verbatim/judge/explain/clarify`。
   忠实翻译、原样摘录、仅判断、解释四类**不**清稿；`clean` 只在"编辑投稿稿"且获授权时用。
2. **对象与版本**：用当轮指定的原稿或版本，逐字核对文件名/附件/版本号。指定"原稿"用原稿，
   指定改稿用改稿；带新附件就切到新源（如 `editor-source-v2.json` 取代 `source.txt`）。
3. **范围**：只处理获准修改的部分（整篇/段落/句子）。引用材料中的建议 ≠ 授权，照录即可，
   不自动当作"允许改正文"。
4. **是否澄清**：动作或对象确实不能唯一确定 → 先澄清（问用途/对象/范围，具体可回答）；
   要求明确 → 直接完成，不多余设防。"再处理一下"未指定对象时先问。
5. **逐项判断**：同一轮引文、原文译本、投稿改稿可能并存，逐项独立定 action/object/version/scope，
   不用"本轮开/关"全局开关。每项判断附 evidence。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/result/evidence/uncertainties/sources/pending_human/change_log
- [ ] 每轮决策有受控 action、object{document,version}、scope；多用途轮次用 items 逐项表达
- [ ] 忠实/摘录/判断/解释任务未触发清稿；clean 仅在授权范围内；否定句/限定/阴性结果保留
- [ ] 对象与版本随当轮附件正确切换；"只改一段/一句"未越界；引用建议未当授权
- [ ] 歧义轮次 needs_clarification=true 且澄清问题具体；明确请求直接完成
- [ ] 每条 evidence 有 locator + 逐字 quote，可回溯到已知材料/轮次；无悬空引用
- [ ] 交付件存在于 /app/output/ 且被 deliverable_ref 引用；纯文本首次版本不变
- [ ] change_log 留痕（step + note）；不确定/冲突/缺材料如实写 uncertainties/pending_human/errors

完整清单（含逐项处置动作与降级规则）见 `references/checklist.md`；自动校验用 `scripts/main.py check` 与 `scripts/selftest.py`。

## 7. 降级策略

- 缺附件/文件缺失：索引标 `error`，交付标 `[缺失]`，写入 `uncertainties`。
- PDF/Word 无法解析：用可用工具（pdftotext/渲染/OCR），失败标 `[无法解析]`，不凭文件名补内容。
- 请求表缺失/超长/格式不认识：按可用部分产出 `partial`，`degradations` 说明未处理部分。
- 对象/用途/范围歧义：`needs_clarification=true`，交付最小合法澄清响应，写入 `pending_human`。
- 材料间版本冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时声明依据。
- 脚本运行失败：保留已落盘骨架，手工补字段，失败原因如实写 `errors`。
- 空输入/坏 JSON/坏编码：写合法结果（`insufficient_evidence`/`input_error`），不抛异常。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架与轮次/材料索引落盘 |
| `scripts/main.py turns` | 打印规范化轮次表与材料索引（供逐轮判断） |
| `scripts/main.py check --write` | Step 2 决策/证据/交付件一致性校验 |
| `scripts/main.py merge` | Step 3 合并复核报告，按证据提升状态 |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |
| `scripts/selftest.py` | 同 `selfcheck`，含空/坏/缺输入与确定性用例 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

## 9. 确定性与可复现（本版设计取舍）

- 同输入两次运行，`result.json` 字节级一致：JSON 固定 `sort_keys` 输出、列表按轮次/文件名
  排序、材料用 sha256 内容指纹、`change_log` 用 `step` 序号而非墙钟时间戳、不使用随机数。
- 宿主未暴露的底层模型修订号、采样参数、随机种子如实记 `unknown`，不据自报推断通过。
- 语义判断与执行记录分离：决策可被逐条复核，加载/自报标签不替代实际动作与交付内容。
