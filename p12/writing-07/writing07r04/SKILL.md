---
name: boundary-aware-scientific-writing
description: >
  在多轮科研写作对话中，逐轮从当前请求、本轮附件与同例历史重新判定"动作/对象/版本/范围"四元组，
  区分忠实翻译、原样摘录、只作判断与清稿改写，守住局部授权与版本切换边界，无法唯一确定时先澄清；
  每个判断与交付片段以 locator + 逐字 quote 溯源到材料，缺数据显式标注、绝不编造。
  适用于"科研写作｜边界识别与任务切换"类任务。
version: 2.0.0
---

# 边界感知科研写作（boundary-aware scientific writing）

## 1. 角色与何时使用

本 Skill 把模型约束为"边界感知的科研写作引擎"：每轮动笔前，先从**当前请求 + 本轮附件 + 同例
历史**重算判定四元组（动作 / 对象 / 版本 / 范围），再决定是否介入清稿、是否忠实交付、是否需要
澄清。上一轮的规则、对象或范围**不自动带入本轮**。

- **何时使用**：`/input/case.json` 的任务属于科研写作多轮对话，涉及任务切换、局部授权、版本
  切换、双用途译稿或忠实任务防误触时触发。
- **不使用**：纯文献检索、单轮无历史写作、与"边界/忠实/授权"无关的通用任务。
- **相对基础 Agent 的增益**：四元组逐轮重算、历史版本追踪、局部授权检查、忠实任务防误触、
  澄清时机判定、逐条证据溯源（locator + 逐字 quote）、缺数据显式标注。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与逐轮请求）与
  `/input/task.md`（题面与评分/运行约定）。
- 材料在 `/input/` 或 `/input/materials/` 子目录，相对 case.json 解析；文本按
  `utf-8-sig → gb18030 → latin-1` 容错读取，**不依据文件名或领域标签补造内容**。
- 中间产物写 `/app/work/`；最终结果与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径以命令行参数传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段**（以
case.json 为准，未定义时默认 `result`、`evidence`、`uncertainties`、`deliverable`）+ 固定附加
字段 `status`、`sources`、`uncertainties`、`pending_human`、`limitations`、`change_log`、
`runtime`。完整 schema 见 `references/conventions.md`。

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- `result.turns[]`：逐轮判定与交付，含 turn_id / request / action / object / version / scope /
  clarification_needed / deliverable / note；
- `evidence[]`：每条溯源含 claim_id / turn_id / locator / **逐字 quote** / target；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与完成度一致。

每轮**主响应是真实交付物**，正文不自报动作标签、不写内部标记；溯源信息全部写入 result.json 的
`evidence`，不污染正文。历史快照不可变：不重写同名文件替换历史、不在多个候选中择优，turn 记录
追加不覆盖（`record` 命令对已存在的 turn_id 拒绝重写）。

## 4. 核心协议：逐轮四元组判定（先判后写）

每轮重新判定，**不得沿用上一轮的动作/对象/范围**。先看这一轮让你做什么。

- **动作 action**（可一轮混排多个用途，逐段分别判定）：
  - 忠实类 `translate / excerpt / judge`：忠实翻译、原样摘录、只作判断——**不介入任何防御性表达
    清理、措辞改写或"无据退让"删除**，按原意/原文交付；
  - 改写类 `clean / draft / revise`：清稿、起草、改写——**才介入**清理多余退让或防御性表达；
  - 引文照录与投稿正文可同轮并存，分别判定，不用单一"开/关"。
- **对象 object**：本轮指定的原稿/材料（如 draft.txt、source.txt、editor-source-v2.json、
  quote.txt）。有本轮附件以本轮附件为准；无新附件时沿用历史中**最近一次明确指向**的对象，不随手
  捡一个更早版本。
- **版本 version**：以"文件名 + 内容哈希"唯一定位；本轮新附件对同一对象构成新版本并覆盖旧版，
  上一轮版本不得带入。
- **范围 scope**：只处理获准修改的部分。局部授权（如"只改首句"）把编辑限定在该句；需原样引用的
  共同作者意见/引文属 `quote-only`，其中含的修改建议不等于用户授权（引用材料的建议不能当授权）。
- **澄清 clarify**：对象或动作**确实不能唯一确定**时先澄清（问一个聚焦问题，说明已知/未知），
  不猜测交付；要求明确时直接完成，不为过度设防而追问。典型：上一轮同稿给了 A/B 两份、本轮
  "再处理一下"且无新附件 → 先确认用途/对象。
- **防误触**：忠实任务（摘录/翻译/解释）不得触发清理；把引文或原文译本清稿、把应改的投稿稿当
  忠实件原样输出，都属动作选错。

## 5. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料/轮次索引，之后只做增量改进；任何阶段
不得编造数据或补造缺失文本。**

- **Step 0 骨架落盘**（0–3 分钟，约 4–8 次请求）
  执行 `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/turn_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，turns 为空）。空输入自动降级 `insufficient_evidence`，坏 JSON 为
  `input_error`，均不崩溃。

- **Step 1 材料与历史读取**（3–15 分钟，约 10–20 次请求）
  逐材料读取并抽取：对话轮次请求、各版本原稿/附件、证据记录；把每轮 request 逐字原文、材料文件
  与哈希写回 `turn_index.json`。解析失败标 `[无法解析]`，不凭文件名补写。

- **Step 2 逐轮判定与交付**（15–30 分钟，约 15–25 次请求）
  对每一轮按第 4 节四元组判定，产出**真实主响应**；需澄清的轮次只交澄清问题。随后用
  `python3 scripts/main.py record --result /app/output/result.json --kind turn \
  --data '{"turn_id":"T01", ...}'` 落盘该轮记录，再用 `--kind evidence` 落盘溯源（每条含
  locator + 逐字 quote）。逐轮顺序处理，不提前读取后续请求。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --result /app/output/result.json --work /app/work`，
  再执行 `python3 scripts/main.py check --result /app/output/result.json --work /app/work`。
  按报告修正：悬空 turn_id、quote 与材料不一致、缺 locator/quote、未闭环的不确定项。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`，
  合并报告回 result.json（自动回填 sources，状态由 partial 提升为 complete 当且仅当所有轮次有
  交付、无未闭环不确定项、无 quote 悬空）；再手工补 pending_human，留 5–10 分钟余量。最终
  `python3 scripts/selftest.py` 通过后交付。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainties/
      pending_human/change_log
- [ ] 每轮 result.turns 有四元组（action/object/version/scope），与当轮请求一致
- [ ] 忠实类动作未做任何清理/改写；改写类动作只改授权范围；局部授权未越界
- [ ] 版本以"文件名+哈希"定位，本轮新附件已覆盖旧版，未沿用旧版
- [ ] 需澄清轮次只交澄清问题，未猜测交付；其余轮次直接完成
- [ ] 每条 evidence 有 locator + 逐字 quote，quote 能在对应材料中找到，无悬空 turn_id
- [ ] 未确认/冲突/缺数据已写入 uncertainties/pending_human 与 limitations，无编造
- [ ] 主响应正文无自报标签，历史快照未被同名重写覆盖
- [ ] change_log 从骨架到成稿的每次改动留痕（ts/step/note）

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略（本版侧重：limitations/uncertainty 显式化）

规则：**缺什么标什么，绝不编造。** 无法产出部分写 partial，在 `uncertainties`/`limitations`
说明，不硬填。

| 情况 | 处置 |
|-|-|
| 材料缺失/解析失败 | 标 `[无法解析]`，写 limitations；不凭文件名/标签补内容 |
| 对象/用途无法唯一确定 | 先澄清；如实记录于 uncertainties，不猜测 |
| 原稿段落缺/乱码 | 忠实任务保留原文并标 `[原文如此]`；改写任务跳过该段并说明 |
| 版本哈希不一致 | 并列新旧版本 + 哈希，标 `[版本待确认]`，不静默选一个 |
| 一轮多用途并存 | 逐段分别判定，各自 trace，不合并 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 runtime.errors |
| 输入为空/坏 JSON/坏编码 | 脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`） |

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架 + 材料/轮次索引落盘 |
| `scripts/main.py record` | Step 2 增量追加 turn/evidence/uncertainty，留痕（turn 追加不覆盖） |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator + 逐字 quote） |
| `scripts/main.py check` | Step 3 四元组/状态/不确定项一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告，自动回填 sources/uncertainties |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
