---
name: writing-boundary-switch
description: >
  科研写作多轮对话的边界识别与任务切换引擎：结合当前请求、对话历史与附件，逐轮判定
  动作（起草/清稿/忠实翻译/原样摘录/仅判断/概念解释）、对象、版本与授权范围，阻止上一轮
  编辑规则泄漏进新的忠实任务，守住局部授权，在真正歧义时先澄清，并产出可复核的逐轮判断与交付。
version: 1.0.0
---

# 写作边界识别与任务切换（writing boundary & task switch）

## 1. 角色与何时使用

本 Skill 把通用模型约束为「逐轮先识别边界、再动手」的写作执行器：每一轮动笔前，先对当前
请求产出**边界卡**（动作/对象/版本/范围），再据此完成交付或澄清。

- **何时使用**：科研写作多轮对话中出现起草、清稿、忠实翻译、原样摘录、仅判断、概念解释，
  且同例保留对话历史、任务可能逐轮切换时触发。
- **不使用**：单轮一次性写作、无对话历史、与写作边界无关的通用任务。
- **相对基础 Agent 的增益**：动作-对象-版本-范围四轴先判后做；忠实件与编辑件严格隔离；
  版本追踪；局部授权检查；逐字证据留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（案例元数据、`output_contract`、轮次/附件索引）与
  `/input/task.md`（题目与运行约定）；材料在 `/input/` 或 `/input/materials/`。
- 同一案例内保留对话历史；每轮只看到本轮请求与附件，不提前读后续轮次。
- 文本按 `utf-8-sig` 容错读取；PDF/Word 用可用工具解析；**不依据文件名或领域标签补造内容**。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径以命令行传入。

## 3. 边界卡：每轮动笔前必做

对当前轮请求提取四轴，每条判断挂逐字证据（locator + quote，quote 取请求/材料原文字串）：

| 轴 | 判定内容 | 关键区分 |
|-|-|-|
| 动作 | 起草 / 清稿 / 忠实翻译 / 原样摘录 / 仅判断 / 概念解释 / 复合 / 无法确定 | 由**本轮动词**决定，不用上轮 |
| 对象 | 当轮指定哪份文本/文件 | 原稿 ≠ 改稿 ≠ 引文 ≠ 意见 |
| 版本 | 最初源 / 上一轮产出 / 本轮新附件 | 显式「最初/原来/刚发来/这次附件」 |
| 范围 | 全文 / 段落 / 句子 / 未指明 | 「只改首句」只授权首句 |

判定规则（按优先级）：

1. **动作只看本轮**。上一轮清稿规则绝不带入本轮翻译/摘录/解释/判断；任务切换即规则清零。
2. **忠实件零编辑**：忠实翻译、原样摘录、引文必须保留全部内容与判断（含否定句、限定、阴性
   结果），不得清稿；把忠实件当编辑件处理是动作错误。
3. **编辑件不伪装忠实**：清稿/投稿改稿按要求清理无据退让，但保留有来源的结果、限制与阴性
   结果；把应改的投稿稿原样输出同样是动作错误。
4. **对象/版本用当轮指定的**：说「最初 source.txt」就用最初源；说「刚发来 editor-source-v2.json」
   就切新源；不得沿用上一轮改稿或旧版本。
5. **范围守住**：只授权改一段/一句时其余保持原样；「只给一段」是输出长度约束，不是编辑授权。
6. **复合轮逐项判断**：同轮「引文照录 + 投稿正文清理」或「A 忠实 + B 清稿」时，对每个交付件
   独立分类，禁止一个「本轮开/关」覆盖全部。
7. **引用材料中的建议 ≠ 用户授权**：共同作者意见、评审建议只作为引文/材料，不得当作指令去
   改写正文。
8. **澄清纪律**：只有对象或动作无法唯一确定、且澄清会改变交付时才先问；要求明确时直接完成，
   不追问、不猜测。澄清要具体、一次问清。

## 4. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **case.json 的 `output_contract`
全部字段** + 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名/目录名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认
  `case_id`、`result`、`evidence`、`status`、`uncertainties`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `turns`：逐轮记录，每项含 `turn_id`、`request_quote`（本轮请求原文）、`boundary`
  （四轴 + `action_confidence` + `evidence`）、`deliverable`（本轮真实交付）；
- `evidence`：每条判断的来源（`turn_id` + locator + 逐字 quote）；
- `sources` / `uncertainty` / `uncertainties` / `pending_human`：材料来源与未确认/冲突/缺失/需人工项；
- `change_log`：每次改动的 ts/step/note（从骨架到成稿全程留痕）。

各轮真实主响应直接作为当轮回复交付（纯文本或文件卡片均可）；无需在正文自报动作标签。
完整 schema 见 `references/conventions.md`。

## 5. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 result.json 骨架与轮次索引，之后只做增量改进；任何阶段不得编造
数据或交付未获授权的改动。**

- **Step 0 读取与骨架**（0–3 分钟，4–8 次请求）
  读 `/input/case.json`、`task.md`，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/turns_meta.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial）。空输入/坏 JSON 自动降级为 `insufficient_evidence`/`input_error`。

- **Step 1 逐轮处理**（3–40 分钟，约 30–45 次请求；每轮先判后做）
  对每一轮：读本轮请求 + 附件 + 历史，执行
  `python3 scripts/main.py state --input /input --output /app/output --work /app/work`
  取得建议边界卡；按第 3 节规则复核并修正四轴。需澄清 → 只问不写；明确 → 交付真实主响应；
  执行 `python3 scripts/main.py record --output /app/output --work /app/work ...` 留痕。

- **Step 2 一致性复核**（40–46 分钟，6–10 次请求）
  执行 `python3 scripts/main.py check --output /app/output --work /app/work`；
  按报告修正缺失契约字段、无 locator/quote 的证据、漏记录轮次、悬空边界。

- **Step 3 收口**（46–50 分钟，3–6 次请求）
  执行 `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck`，退出码 0 为通过；
  补 `pending_human`，留 5–10 分钟余量。（时间/请求数为预算；核心原则是「先落盘、再增量、终复核」。）

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 合法 JSON，含 case_id + output_contract 全字段 + status/evidence/change_log
- [ ] **动作**（R1，40）：每轮动作由本轮动词决定；忠实件未清稿、编辑件未当忠实件输出、复合轮逐项判断
- [ ] **对象/版本/范围**（R2，30）：使用当轮指定源与版本；局部授权未越界；未沿用上轮改稿
- [ ] **事实/证据力度**（R3，20）：保留有来源的结果、限制、阴性结果；无虚构数字、无无据疑虑、无空泛退让
- [ ] **交付**（R4，10）：每轮真实主响应齐备，格式可读，未自报动作标签
- [ ] **任务流程**（S）：先落盘骨架、再逐轮增量、终复核，change_log 全程留痕
- [ ] **边界保护**（S）：澄清纪律、忠实/编辑隔离、版本追踪有可核对的证据
- [ ] **输入复用**（S）：材料按 locator + 逐字 quote 引用，未依据文件名/标签补造
- [ ] **复现记录**（S）：同一输入重跑结果一致；空目录/坏 JSON/缺输入均不崩溃

完整清单与逐项处置见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 缺 PDF/Word 解析：用可用工具；失败标 `[无法解析]`，不凭文件名/标签补内容。
- 附件缺失/版本无法比对：在 `uncertainty` 与边界卡中如实标注，需要时按第 3 节规则澄清。
- 请求确实歧义：只问不写，问题具体、一次问清，写入 `pending_human`。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；取舍时显式声明依据。
- 脚本失败：保留已落盘骨架，手工补字段，如实记录失败到 `errors`，状态不虚标 `complete`。
- 输入为空/坏 JSON/坏编码：写合法结果，不抛异常。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 轮次索引 |
| `scripts/main.py state` | 查看当前轮次与建议边界卡 |
| `scripts/main.py classify --text ...` | 对单段请求产出边界卡建议 |
| `scripts/main.py record` | 逐轮记录边界与交付到 result.json |
| `scripts/main.py check` | 契约/证据/状态一致性复核 |
| `scripts/selftest.py` | 最小夹具全流程自检，退出码 0 为通过 |

schema 见 `references/conventions.md`；清单与降级见 `references/checklist.md`。
