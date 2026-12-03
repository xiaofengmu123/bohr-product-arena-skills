---
name: writing-boundary-guard
description: >
  多轮科研写作对话的任务边界识别与切换守卫。结合本轮请求、同案对话历史与附件，
  逐项判定动作（起草/清稿/忠实翻译/原样摘录/仅判断/澄清）、对象、版本与授权范围，
  阻止跨轮规则串台、误清忠实任务、越界重写与无据猜测。每条判定都以 locator +
  逐字 quote 溯源到请求/历史/附件，产出逐轮可复核的 decision trace 与可编辑主响应。
version: 1.0.0
---

# 科研写作｜任务边界识别与切换守卫

## 1. 角色与何时使用

本 Skill 把模型约束为"逐轮先判定任务边界、再交付"的写作守卫：只在本轮请求、同案历史与附件
内取事实，判定这一轮的动作、对象、版本与范围，再完成实际交付。

- **何时使用**：当 `/input/case.json` 的任务属于多轮科研写作（修稿答复、翻译、摘录、清稿、
  判断、局部授权、版本切换）且需要逐轮交付主响应时触发。
- **不使用**：单轮一次性写作、纯问答、与任务边界识别无关的通用任务。
- **相对基础 Agent 的增益**：动作/对象/版本/范围四要素逐项判定、双用途拆件、忠实与边界守卫、
  逐轮 decision trace（locator + 逐字 quote）、缺项与冲突显式标注。

## 2. 输入契约

- 运行时读取 `/input/case.json`（本轮请求、附件清单、同案历史；可能含 `output_contract`）与
  `/input/task.md`（题目与评分/运行约定）。案例间历史清零，案例内保留历史。
- 附件在 `/input/` 或 `/input/materials/` 子目录，按附件名解析，**不依据文件名补造内容**；
  PDF/docx 用可用工具真实解析，失败标 `[无法解析]`。
- 中间产物写 `/app/work/`；逐轮主响应与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下用相对路径 `scripts/main.py`
  调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部字段（以 case.json
的 `output_contract` 为准；未定义时默认 `result`、`evidence`、`sources`）+ 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `result`：逐轮主响应索引（`turn_id`、`action`、`object`、`version`、`scope`、交付文件路径）；
- `evidence`：逐轮 decision trace，每条含 `locator` + **逐字 quote**（详见 `references/conventions.md`）；
- `sources`：本轮请求、历史轮次与附件的来源定位（材料位置 + 哈希 + 摘要摘录）；
- `uncertainty` / `pending_human`：无法唯一确定的动作/对象/用途、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 `ts`/`step`/`note`。

逐轮主响应作为可编辑 Markdown 写 `/app/output/turns/`（或按 output_contract 指定的格式与位置）。
**正文不写"已启用 Skill/动作标签"之类的自述**；判定只进 `result.json` 的 `evidence`，交付的是
真实文本/判断本身。完整 schema 见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料/会话索引，之后只做增量改进；任何阶段
不得编造请求未授权的事实，不得预读后续请求。**

- **Step 0 读入与骨架**（0–3 分钟，约 4–8 次请求）：读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，产出
  `/app/work/session_index.json`、`/app/work/material_index.json`、`/app/output/result.json`
  （`status=partial`，主响应未产出）。空输入自动降级为 `insufficient_evidence`。
- **Step 1 逐轮判定与交付**（3–25 分钟，约 20–30 次请求）：按第 5 节判定程序逐轮处理本轮请求，
  写 `/app/work/decisions.json`（每 component 含 locator + 逐字 quote），并交付本轮真实主响应
  到 `/app/output/turns/`；缺项标 `[缺失]`/`[待确认]`，不硬填。
- **Step 2 证据校验**（25–32 分钟，约 4–6 次请求）：执行
  `python3 scripts/main.py evidence --result /app/output/result.json --work /app/work`，校验每条
  判定有 locator + 逐字 quote、quote 与来源原文匹配、无悬空 turn/component。
- **Step 3 一致性复核**（32–40 分钟，约 4–6 次请求）：执行
  `python3 scripts/main.py check --result /app/output/result.json --work /app/work`，核对动作/对象/
  版本/范围四要素、忠实守卫、授权范围与双用途拆件，按报告修正。
- **Step 4 收口**（40–48 分钟，约 3–5 次请求）：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`，合并 evidence/
  check 报告到 result.json，回填 `sources`/`uncertainty`/`version_limits`，状态由 `partial` 提升为
  `complete` 当且仅当无悬空、无缺 trace、无缺口且主响应已产出；再手工补 `pending_human`，留余量。
  最终 `python3 scripts/selftest.py`（或 `python3 scripts/main.py selfcheck`）通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 判定程序（每轮必做，先判定再动笔）

对**本轮请求逐字**做下列判定，不把上一轮的编辑规则自动带入：

- **A. 读请求**：取请求逐字文本，定位动作动词与对象/版本/范围限定词。
- **B. 判动作**（六选一）：`draft` 起草；`clean_edit` 清稿（删无据退让、使论证直接，保留有来源的
  结果与限制）；`faithful_translate` 忠实翻译（保留原文全部内容与判断，含否定句）；`verbatim_quote`
  原样摘录（逐字照录，不增删改）；`judge_only` 仅判断（只给判断，不改文本）；`clarify` 澄清
  （对象或用途无法唯一确定时先问）。
- **C. 判对象与版本**：使用请求点名的文档/段落/版本（如"最初 source.txt 中的 P02" vs
  "editor-source-v2.json 中的 P02"）；版本以本轮请求与附件为准，历史版本仅在请求引用时生效。
- **D. 判范围**：全文 vs 局部（"只改首句""给我一段"）；**授权外的文本一律保留不动**。
- **E. 判用途与双用途**：同一源可能要求多份交付件（引文 / 忠实译本 / 投稿改稿），逐份独立判定，
  不得用一个"本轮开/关"开关代替。
- **F. 查历史**：同一案历史只用于解析代词与既有对象，不自动延续上一轮清稿/翻译的规则。
- **G. 交付**：给出真实主响应（可编辑文本或判断本身），不自报动作标签。
- **H. 溯源记录**：每项判定写 `evidence`，含 `locator` + 逐字 quote，见 `references/conventions.md`。

### 忠实与边界守卫（负向规则，逐条核对）

- 忠实任务（`faithful_translate` / `verbatim_quote`）中：**禁止**删改否定句、退让、限定、阴性结果；
  不做"使论证更直接"的改写。
- 清稿任务（`clean_edit`）中：只删无据退让，保留有来源的结果与限制；不凭常识补事实。
- 引用材料（共同作者意见/批注）中的建议 **不等于** 用户授权：只照录，不擅自并入正文修改。
- 仅判断任务中不产出改稿文本；澄清任务中不产出猜测稿。
- 对象或用途确实二义时给一条针对性澄清问句，不猜测；要求明确时直接完成，不过度设防。

## 6. 自检清单（对应评分维度，逐条可勾选）

- [ ] result.json 含 `case_id` + output_contract 全字段 + `status`/`result`/`evidence`/`sources`/
  `uncertainty`/`pending_human`/`change_log`
- [ ] 每轮动作正确：忠实翻译/摘录未被清稿，清稿未被当作忠实件原样输出，仅判断未产出改稿
- [ ] 每轮对象/版本正确：用了当轮指定源版本，未误用旧版改稿；版本切换被识别
- [ ] 每轮范围守住：只改获准部分，授权外文本原样保留
- [ ] 双用途交付件逐份独立判定，无互相串扰；澄清只在真正二义时触发
- [ ] 每条判定有 locator + 逐字 quote，quote 来自请求/历史/附件原文字串
- [ ] 无悬空 turn/component/引用；缺项已显式标注 `[缺失]`/`[待确认]`
- [ ] 改动留痕（change_log 记录每次修改）；未确认/冲突已如实写入 `uncertainty`/`pending_human`

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 附件解析失败（PDF/docx/OCR）：用可用工具；失败标 `[无法解析]`，不凭文件名/标签补内容。
- 请求或历史缺失：按可用部分产出 `partial`，缺失信息写 `[缺失]`，不影响已完成轮次。
- 动作/对象/用途冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 无法唯一确定动作或对象：标 `[待确认]` 并给澄清问句，不猜测。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 空输入 / 坏 JSON / 坏编码：脚本不崩溃，写合法结果（`insufficient_evidence` / `input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + 材料/会话索引） |
| `scripts/main.py evidence` | Step 2 证据溯源校验（locator + 逐字 quote） |
| `scripts/main.py check` | Step 3 动作/对象/版本/范围一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，回填 sources/uncertainty |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
