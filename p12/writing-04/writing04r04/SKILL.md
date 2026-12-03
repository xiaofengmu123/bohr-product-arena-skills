---
name: contextual-ai-edit-review
description: >
  在科研稿件编辑复核中，对脚本圈出的疑似 AI 式表达逐项做语境判别：把"形式命中"与"应修改"分开，
  保护承担定义、条件、方法顺序、证据限定与结论边界的正常学术表达。强制二元输出（应修改/应保留），
  每项给出命中特征、语境功能、可回查依据（locator+逐字 quote）与处理方向；不改写原文、不扩大候选范围。
  缺证据/冲突/歧义显式写入 uncertainties/pending_human，绝不补造。适用于科研写作类"语境判别"任务。
version: 2.0.0
---

# 科研写作｜语境判别：AI 特征是否构成编辑问题

## 1. 角色与何时使用

本 Skill 把通用模型约束为"语境化编辑判别器"：脚本只负责**稳定定位**疑似 AI 式表达，
本 Skill 负责判断该候选**在当前语境中是否真的构成编辑问题**。

- **何时使用**：当 `/input/case.json` 的任务要求对候选锚点做"应修改 / 应保留"二选一判断，
  且输入含带锚点的 Word 原稿与候选清单时触发。
- **不使用**：改写润色、凭空写作、全文评语、与候选无关的通用问答。
- **相对基础 Agent 的增益**：`.docx` 高亮锚点真实抽取、候选↔正文逐字定位、形式命中与编辑
  结论分离、边界保护清单、不确定项显式化与可复核的 result.json。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、候选清单、材料与约束）与 `/input/task.md`（题目与评分约定）。
- 科研材料按题面提供，可能在 `/input/` 或 `/input/materials/` 子目录；`.docx` 用标准库
  `zipfile+ElementTree` 真实解析（提取正文与黄色高亮 span），**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下用相对路径
  `scripts/main.py` 调用，路径以命令行参数传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + `output_contract` 全部字段 + 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用输入目录名；
- `output_contract` 字段：以 case.json 的 `output_contract` 为准；未定义时默认
  `case_id`、`result`、`evidence`、`status`、`uncertainties`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources` / `evidence`：材料条目与逐项证据映射（locator + 逐字 quote）；
- `uncertainties` / `pending_human`：无法确认、冲突、缺失、需人工裁定项；
- `change_log`：每次改动的 ts/step/note。

主结果在 `result[]`，每项包含：`id`、`feature`（观察到的表达特征）、`verdict`
（仅 `应修改`/`应保留`）、`function`（语境功能）、`evidence.locator`+`evidence.quote`
（可回查依据）、`direction`（处理方向）、`uncertainty`。完整 schema 见
`references/conventions.md`。**不改写原文、不输出改写稿、不扩大候选范围。**

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得编造数据。**

- **Step 0 骨架与索引（0–3 分钟，约 3–6 次请求）**
  执行 `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/material_index.json`、`/app/work/contract_meta.json` 与
  `/app/output/result.json`（status=partial，每个候选 verdict=PENDING）。空输入自动降级为
  `insufficient_evidence`。随后读 `material_index.json`，确认候选 id、locator、quote 与上下文。

- **Step 1 逐候选语境判别（3–15 分钟，约 15–25 次请求）**
  对每个候选执行同一判定链：(a) 定位候选所在句与相邻句；(b) 识别形式特征（比较句、编号结构、
  强调语、绝对化、无信息包装等）；(c) 判断语境功能——它是否承担**正式定义、适用条件、否定范围、
  方法顺序、证据限定、结论/临床边界、章节功能**；(d) 问"删除或改写后是否损失关键语义"；
  (e) 得二元结论：**损失关键语义→应保留；冗余包装/误导/过度断言且不损失语义→应修改**；
  (f) 写 `direction`：只清理什么、不可丢失什么。逐项把 `verdict` 从 PENDING 改为二选一并
  写回 `result.json`。

- **Step 2 证据补全与不确定项（15–25 分钟，约 8–15 次请求）**
  核对每项 `evidence.quote` 为材料逐字片段，`locator` 能回指段落；无法定位或语境不足时如实
  写 `[未定位]`/`[待确认]`，并同步登记到 `uncertainties`；材料冲突并列各方并标 `[冲突待确认]`。
  把 claim 级证据回填 `evidence[]`。

- **Step 3 一致性复核（25–35 分钟，约 6–10 次请求）**
  执行 `python3 scripts/main.py evidence --result /app/output/result.json
  --index /app/work/material_index.json --work /app/work`，再执行
  `python3 scripts/main.py check --result /app/output/result.json
  --index /app/work/material_index.json --work /app/work`。按报告修正悬空/重复/越界 id、
  非法二元值、缺 locator/quote、空字段、未登记的不确定标记。

- **Step 4 收口（35–45 分钟，约 4–8 次请求）**
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并 evidence/check 报告并收口状态（无悬空、无缺 trace、无缺口、无 PENDING 才可
  complete）；补 `pending_human`；留 5–10 分钟余量。最终执行
  `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 判定速查（特征 → 语境功能 → 二元结论）

判定的唯一依据是候选在当前语境中的**功能**，不是命中脚本特征本身。每项先问：
**删除或改写该表达后，是否损失关键语义？** 损失则保留；不损失且属冗余/误导/过度断言则修改。

必须保护的语境功能（命中即倾向"应保留"，除非有硬证据表明其虚假或与上下文矛盾）：

1. 正式定义（"X 定义为 / 指的是"）；
2. 适用条件与限制（"当… / 仅当 / 在…条件下 / 除非"）；
3. 否定与例外范围（"并非所有 / 不排除 / 例外"）；
4. 方法与操作顺序（"首先→其次→然后" 对应真实步骤或优先级）；
5. 证据强度限定（"初步表明 / 提示 / 倾向 / 可能 / 限于样本"）；
6. 结论、临床或推广边界（"尚不能 / 仅适用于 / 不推广至"）。

典型"应修改"（无信息包装或误导，且删除不损失语义）：

1. 空洞套话（"众所周知 / 值得注意的是 / 在当今时代"）；
2. 无统计支撑的拔高（"显著优于" 而材料未给显著性）；
3. 装饰性编号（可合并的并列项，非顺序依赖）；
4. 把观察写成因果、把相关写成证明（观察性研究写"导致 / 证明"）；
5. 与相邻句矛盾的强调或限定。

特征分类速查：

| 形式特征 | 承担关键语义 → 应保留 | 冗余/误导 → 应修改 |
|-|-|-|
| 比较句 | 程度排序、剂量/疗效与对照组的限定比较 | 无依据的绝对优劣、跨结论拔高 |
| 编号结构 | 方法步骤顺序、判定优先级、协议顺序 | 纯装饰性列举、可合并并列 |
| 强调语 | 显著性/证据强度标记（显著、初步、倾向） | 空洞强调（众所周知、值得注意的是） |
| 绝对化 | 定义性陈述、逻辑/数学全称 | 观察结果写成"证明/必然/一定" |
| 因果词 | 有研究设计支撑的因果限定 | 观察性研究写成"导致/使" |

遇到材料冲突：并列各方 + 来源并标 `[冲突待确认]`；语境不足以定夺：仍按最可辩护方向
给二元结论，同时在 `uncertainty` 写依据强度与待核点，不硬填"确定"。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + result/evidence/status/uncertainties/change_log
- [ ] 每个候选含 id/feature/verdict/function/evidence/direction，verdict 仅 `应修改`/`应保留`
- [ ] 二元判断基于语境功能，不是"命中脚本特征即判错"；纯连接/程度排序/编号结构/强调语各自判定
- [ ] 每条 quote 为材料逐字片段，locator 可回指原文，无悬空/重复/越界 id
- [ ] "应保留"说明保护的定义/条件/顺序/证据边界/结论边界；"应修改"说明只清理对象与不可丢失信息
- [ ] 不改写原文、不扩大候选范围、候选之外不写评语
- [ ] 全部 `[待确认]`/`[缺失]`/`[无法解析]`/`[冲突待确认]`/`[待核]` 已登记 uncertainties
- [ ] change_log 记录每次改动；status 与实际完成度一致

完整清单与逐项处置见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级与不确定性策略（缺什么标什么，绝不编造）

- 缺 `.docx` 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补内容。
- 旧版 `.doc`：标准库不支持，标 `[无法解析]`，提示转 .docx 或仅用候选清单。
- 候选锚点未在正文定位：`locator=[未定位]`，quote 用清单原文并标 `[待确认]`。
- 无 Word 材料/无候选清单：status=`insufficient_evidence`，列缺口，不生成示例判断。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 语境不足：仍按最可辩护方向给二元判断（评分要求二选一），同时在 `uncertainty` 说明依据强度
  与待核点，绝不硬填"确定"。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 + `.docx` 高亮抽取 |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote 可回查） |
| `scripts/main.py check` | Step 3 覆盖/二元/状态/不确定项一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告，回填 sources/uncertainty 并收口状态 |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
