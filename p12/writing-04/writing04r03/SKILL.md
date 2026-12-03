---
name: ai-feature-contextual-review
description: >
  对科研稿件中由确定性脚本圈出的疑似 AI 式表达逐项做语境判别，把"命中某种形式"与"应修改"分开。
  每个候选输出：候选编号、观察到的表达特征、二选一结论（应修改/应保留）、语境功能、可回查依据、
  处理方向与不可损失信息；不改写原文、不扩大候选范围。保护承担正式定义、适用条件、否定范围、
  方法顺序、证据限定与结论边界的正常学术表达。核心保证：结论逐项可回查原文、同输入两次运行产物
  逐字节一致（确定性）。适用于科研写作类"AI 特征是否构成编辑问题"的二元判定任务。
version: 1.0.0
---

# AI 特征语境判别（contextual AI-feature review）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"语境化编辑复核引擎"：对脚本稳定定位的每个候选，只做**二元判定**
（应修改 / 应保留）并给出可回查依据，绝不改写原文、绝不新增处理对象。

- **何时使用**：`/input/case.json` 的任务为"对带候选锚点的科研稿件，逐项判断疑似 AI 式表达是否
  构成编辑问题"，且要求二选一结论 + 语境功能 + 依据 + 处理方向时触发。
- **不使用**：无候选清单的全文改写、纯写作生成、文献检索、仅问答，或要求输出改写稿的任务。
- **相对基础 Agent 的增益**：黄色高亮锚点自动提取、候选编号规范化与覆盖校验、quote 可回查校验、
  幂等 seal 与逐字节确定性、边界保护红线清单。

## 2. 输入契约

- 运行时读取 `/input/case.json`（候选清单、作者编辑范围与锁定要求、术语/研究设计说明）与
  `/input/task.md`（题目与评分约定）；材料可能在 `/input/` 或 `/input/materials/`。
- Word 材料为 `.docx`：脚本用标准库 zipfile + ElementTree 直接解析 `word/document.xml`，
  提取正文段落与**黄色高亮**候选锚点，不需 python-docx。产物写 `/app/work/manuscript.txt`
  供逐段回读（`¶N` 编号 + `[高亮]` 片段）。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下用相对路径
  `scripts/main.py` 调用，路径以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，含 `case_id` + 题面统一字段 + 本 Skill 附加字段：

- 题面统一字段：`case_id`（来自 case.json 的 `id`/`case_id`）、`result`（主结果）、`evidence`
  （可回查依据）、`status`（complete/partial/insufficient_evidence/input_error/failed）、
  `uncertainties`（未报告/冲突/权限/适用边界）。
- 附加字段：`sources`（材料来源）、`pending_human`（需人工确认项）、`change_log`（改动留痕，
  确定性 `seq/step/note`，无时间戳）。

`result[i]` 每候选六字段（R4）+ 边界保护字段（R3）：`candidate_id`、`verdict`（仅
`应修改`/`应保留`）、`features`（观察到的表达特征）、`contextual_function`（语境功能）、
`evidence`（`{locator, quote}`，quote 必须为材料逐字子串）、`handling_direction`（处理方向）、
`protected`（不可损失信息/必须保护内容）。完整 schema 见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架，之后只做增量改进；任何阶段不得编造数据、
候选编号或判定。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）：读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `work/material_index.json`、`work/contract_meta.json`、`work/manuscript.txt` 与
  `/app/output/result.json`（status=partial，候选为未判定骨架）。空输入自动降级
  `insufficient_evidence`/`input_error`。

- **Step 1 材料索引与锚点核对**（3–15 分钟，约 10–20 次请求）：回读 `manuscript.txt` 与
  `material_index.json`；核对候选编号清单、黄色高亮片段与 `suggested_alignment`（数量相等时
  按序配对仅为启发，须依 case.json 候选描述确认）；记录冲突与缺口到 `uncertainties`。

- **Step 2 逐项判定**（15–35 分钟，约 15–30 次请求）：按候选编号**字典序**逐项执行第 5 节
  "三问判决法"，把六字段写入 `result[i]`；不回填顶层 `evidence`/`sources`（由 seal 投影）。

- **Step 3 一致性复核**（35–42 分钟，约 6–10 次请求）：执行
  `python3 scripts/main.py check --result /app/output/result.json --index /app/work/material_index.json --work /app/work`；
  按报告修正缺项/越界/重复、空字段、quote 不可回查项。重跑 `check` 至无 errors。

- **Step 4 收口**（42–50 分钟，约 3–6 次请求）：执行
  `python3 scripts/main.py seal --result /app/output/result.json --index /app/work/material_index.json --work /app/work`；
  seal 投影顶层 `evidence`/`sources`、收敛 `status`、写幂等 `change_log` 与 `sealed_digest`。
  再跑一次 `seal` 确认 `result.json` 字节一致；`python3 scripts/selftest.py` 退出码 0 后交付。
  留 5–10 分钟余量。

## 5. 三问判决法（每候选必执行）

1. **定位摘录**：在 `manuscript.txt` 找到候选所在句，摘录该句与前后 1–2 句为语境证据
   （C01 重本段与相邻句；C03 需回看更远上下文：命题、伦理边界、理论框架、方法顺序、价值表述）。
   `evidence.quote` 必须是原文逐字子串。

2. **形式观察 → 功能归位**：先记下命中的形式特征（比较句/编号结构/强调语/连接词/程度副词），
   再判断它在当前语境的**实际功能**，归入：正式定义、适用/纳入条件、否定范围、方法步骤顺序、
   证据限定、结论边界、程度排序/比较、纯连接、强调、章节功能。形式命中 ≠ 应修改。

3. **损失检验 + 判决**：
   - 判 `应修改`，当且仅当：该表达在当前语境无信息增量 / 逻辑关系错配（如无因果用"因此"）/
     夸大结论，**且**删除或削弱它不损失定义、条件、否定、方法顺序、证据边界或结论边界。
     处理方向只说明清理对象与保留内容，不写改写稿。
   - 否则判 `应保留`，并在 `protected` 写明必须保护的功能。
   - **保护优先**：承担正式定义、方法步骤、适用条件、否定范围或证据边界的候选，无具体可引依据
     不得判 `应修改`；存疑一律 `应保留`。这是严重误伤红线（见 `references/checklist.md` D 节）。

体裁化语境提示（依题面公开描述，供归位参考）：

| 体裁 | 常应保留（保护其功能） | 常应修改（越界/错配/冗余） |
|-|-|-|
| C01 医学综述 | 程度排序、纯连接、临床适用范围、证据限制、因果限定 | 无信息强调、错配连接、把相关说成因果 |
| C02 生态学论文 | 结果解释、限制语、测量互证、效应大小与不确定性 | 由观察性研究过度推出管理处方、超出证据的结论 |
| C03 社会学论证 | 研究命题、伦理边界、理论框架、方法顺序、价值表述、证据约束 | 无信息强调、方法顺序错乱、价值与事实混同 |

## 6. 自检清单

逐条可勾选清单（含与 R1–R4 / S1–S4 的映射与处置动作）见 `references/checklist.md`；自动校验用
`python3 scripts/main.py check` 与 `scripts/selftest.py`。关键项：候选全覆盖无越界、二值合法、
quote 可回查、六字段齐全、不改写不扩候选、status 诚实、seal 幂等。

## 7. 降级策略

- docx 损坏/非标准：`docx_errors` 记录，正文不可读标 `insufficient_evidence`，不凭文件名补写。
- 候选清单缺失/解析失败：`status=insufficient_evidence`，`uncertainties` 说明，不编造编号。
- 候选数与高亮数不等：不强制对齐，`suggested_alignment` 留空，由 Agent 依候选描述核对。
- 材料冲突：并列各方 + 来源写入 `uncertainties`；无法确认写 `pending_human` + `partial`。
- 脚本失败：保留已落盘骨架，手工补字段，如实记录到 `errors`/`uncertainties`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0：输入发现 + docx/高亮解析 + partial 骨架落盘 |
| `scripts/main.py check` | Step 3：schema/覆盖/二值/证据可回查/status 诚实性校验 |
| `scripts/main.py seal` | Step 4：幂等收口（确定性序列化 + 投影 + sha256 摘要） |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema 与确定性规则）、`references/checklist.md`（清单与降级）。
