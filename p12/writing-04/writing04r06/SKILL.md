---
name: ai-editing-context-judge
description: >
  对科研稿件中由确定性脚本圈出的疑似 AI 式表达候选做语境判别，把“形式命中”与
  “应修改/应保留”分开。逐候选输出编号、观察到的表达特征、二选一判断、语境功能、
  可回查依据与处理方向；不改写原文、不扩大候选范围，保护定义、适用条件、否定范围、
  方法顺序、证据限定与结论边界。以 candidate_model.json 为单一事实源，result.json
  由它投影生成，可逐项复核。适用于科研写作“AI 特征编辑判定”类任务。
version: 1.0.0
---

# 科研写作｜语境判别：AI 特征是否构成编辑问题

## 1. 角色与何时使用

本 Skill 把通用模型约束为“候选级语境判别引擎”：只对给定候选做二选一编辑判断，逐条
回指原文，不改写、不扩范围，保护承担学术功能的正常表达。

- **何时使用**：`/input/case.json` 的任务属于“对脚本圈出的疑似 AI 式表达逐项判定
  应修改/应保留”时触发。
- **不使用**：需要改写整稿、纯文献检索、无候选清单凭空审稿、与编辑判定无关的任务。
- **相对基础 Agent 的增益**：真实解析 Word 黄色高亮锚点；以候选模型
  `candidate_model.json` 把“形式触发—语境功能—二选一判断—保护集”四层显式分离，
  单一事实源投影出 `result.json`，使每个判断都可复核、可追溯。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务、候选清单、作者范围/锁定要求、术语与研究设计
  说明、output_contract）与 `/input/task.md`（题目与评分约定）。
- 原稿是带黄色高亮候选锚点的 Word（.docx）。Skill 用纯标准库解析 `word/document.xml`，
  提取段落文本与高亮区间，**不依据文件名或体裁标签补造候选**；找不到 docx 时降级为
  纯文本并如实标注 `[无法定位锚点]`。
- 候选清单来自 case.json（常见键 `candidates`/`candidate_list`/`items`/`flagged`，
  兼容列表/字符串/字典）；按“逐字 quote 匹配优先、文档顺序兜底”对齐高亮区间。
- 中间产物写 `/app/work/`；最终 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层 = `case_id` + output_contract 全部字段 +
固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- `result`：主结果 = 每候选一条，字段 `candidate_id`、`verdict`（仅 `应修改`/`应保留`）、
  `observed_features`、`contextual_function`、`evidence`（`anchor_locator`+`anchor_quote`
  +`context_quote`+`evidence_chain`）、`handling_direction`（`action`+`preserve`）；
- `evidence`：扁平证据清单，每条含 `candidate_id` + `locator` + 逐字 `quote`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`；
- `uncertainties`：未报告、冲突、权限与适用边界（`uncertainty` 为兼容别名）；
- `sources` / `pending_human` / `change_log` / `errors` / `degradations` / `runtime`。

`result` 与 `evidence` **由 `candidate_model.json` 投影生成**（`merge` 子命令），保证
二者与中间表示逐字一致。完整 schema 见 `references/conventions.md`。

## 4. 中间表示与可复核（本包的核心设计）

判断不一次性产出，而是落在结构化中间产物 `/app/work/candidate_model.json` 上；它是
单一事实源，`result.json` 只是它的投影，评审可同时打开两者复核。

每个候选的四层模型（surface form → contextual role → decision → protection set）：

1. `anchor`：段落号 + 逐字 `quote` + 上下文（锚点句、前句、后句、相邻段，供 C03 回看
   更远语境）；
2. `formal_triggers`：脚本命中的表面形式（比较句/编号结构/强调语/连接词/程度排序…），
   只描述、不判定；
3. `contextual_function` + `load_bearing`：该表达在此语境承担的功能，以及删去后是否
   丢失定义/条件/顺序/限定/边界信息（负载测试）；
4. `verdict`（`应修改`/`应保留`）+ `rationale`（证据链）+ `handling_direction`
   （`action` 只清理什么 + `preserve` 不可丢失信息）。

`/app/work/case_plan.json` 记录体裁、候选数、读取策略与锁定要求；`material_extract.json`
记录 Word 解析结果与高亮区间，供复核“quote 确在原文”。

## 5. 判断方法（形式命中 ≠ 编辑结论）

对每个候选按固定五步，**先落判断依据，再给二选一结论**：

1. **定位**：读 `anchor.quote` 与上下文，确认候选所在句、相邻句/段（C03 回看更远）。
2. **识别形式**：如实记录脚本命中形式，明确“命中 ≠ 应修改”。
3. **确定语境功能**：纯连接/程度排序，还是定义、适用条件、否定范围、方法顺序、
   证据限定、结论边界、章节功能。
4. **负载测试**：删去或改写后是否有上述信息丢失？丢失 → `应保留`；不丢失（仅包装/
   连接/强调、无信息量）→ `应修改`。
5. **边界与方向**：`应保留` 说明必须保护的定义/条件/否定/顺序/证据或结论边界；
   `应修改` 说明只清理的表面对象与不可丢失信息。

硬规则：不改写原文；不扩大候选范围（候选之外全文评语不计分、按越界处理）；命中脚本
特征、罗列 AI 词、复述规则定义都不能替代语境依据；判断唯一，不写“视情况而定”。

常见保护锚点（→ `应保留`）：正式/操作性定义、适用条件（仅当/除非/若…则）、否定范围、
方法顺序与步骤编号、证据限定（suggest/may/observational 等）、结论边界（适用范围/
不足以支持）、承担篇章结构的总结过渡。
常见修改锚点（→ `应修改`）：无负载连接词堆叠、无量化支撑的空泛强调、无比较基准的
程度排序、无递进的冗余编号、与正文重复的包装性总结句。

## 6. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟先落盘一版 partial 结果骨架与候选模型，之后只做增量改进；任何阶段
不得编造判断依据。**

- **Step 0 读取与骨架**（0–180 秒，≤6 请求）
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `material_extract.json`、`case_plan.json`、`candidate_model.json`、
  `result.json`（status=partial）。空输入自动降级 `insufficient_evidence`。

- **Step 1 逐候选判断**（180–600 秒，≤30 请求）
  读 `candidate_model.json` 与 `material_extract.json`，按 §5 五步逐候选填写
  `formal_triggers`/`contextual_function`/`load_bearing`/`protected_elements`/
  `verdict`/`rationale`/`handling_direction`；每请求批量处理 4–6 个候选，缺语境时
  回看更远段落。quote 必须是原文字串，取不到标 `[无法解析]`。

- **Step 2 交叉复核**（600–780 秒，≤20 请求）
  `python3 scripts/main.py validate --model /app/work/candidate_model.json --work /app/work`
  再
  `python3 scripts/main.py check --result /app/output/result.json --model /app/work/candidate_model.json --work /app/work`
  按报告补齐二选一缺失、悬空依据、越界候选、无 quote 项。

- **Step 3 收口**（780–900 秒，≤8 请求）
  `python3 scripts/main.py merge --model /app/work/candidate_model.json --result /app/output/result.json --work /app/work`
  投影 result/evidence，回填 sources/uncertainties/change_log，无悬空、无越界、无缺
  quote 且主产物已产出时把 partial 提升为 complete；补 pending_human；最后
  `python3 scripts/selftest.py` 通过后交付。

（时间为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 7. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/uncertainties/sources/pending_human/change_log
- [ ] 每个候选都有二选一 verdict，无“视情况而定”，无缺项、无重复、无越界候选
- [ ] 每条判断的 anchor_quote 来自原文逐字串，可回到段落号复核
- [ ] 每个“应保留”都写明保护的正式定义/条件/否定/方法顺序/证据或结论边界
- [ ] 每个“应修改”都写明只清理的表面对象与不可丢失信息，未输出改写稿
- [ ] 语境功能、依据、处理方向无冲突；不确定项已写入 uncertainties/pending_human
- [ ] change_log 记录从骨架到成稿的每次改动
- [ ] 缺锚点/缺 quote/冲突/无法判断已如实标注，无编造

完整清单见 `references/checklist.md`；自动校验用 `scripts/selftest.py` 与
`scripts/main.py validate|check`。

## 8. 降级策略

- docx 解析失败：用可用工具重试；仍失败把候选标 `[无法定位锚点]`，不凭文件名补内容。
- 候选清单缺失/与高亮数不符：按文档顺序兜底对齐，多余/缺失写入 uncertainties。
- 语境不足（长距依赖）：回看更远段落；仍不足标 `[待确认]`，status=partial。
- 材料冲突：并列各方依据，标 `[冲突待确认]`。
- 缺软件/坏 JSON/坏编码：脚本不崩溃，写合法 result.json（`input_error`/
  `insufficient_evidence`），失败原因写入 errors。
- 脚本失败：保留已落盘骨架，手工补字段，如实记录到 errors。

## 9. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 解析 Word/候选清单，落盘骨架与候选模型 |
| `scripts/main.py validate` | Step 2 校验候选模型完整性（verdict/quote/依据/方向） |
| `scripts/main.py check` | Step 2 覆盖/越界/一致性检查 |
| `scripts/main.py merge` | Step 3 由候选模型投影 result/evidence 并收口 |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

schema 见 `references/conventions.md`，清单与降级见 `references/checklist.md`。
