---
name: faithful-rewrite
description: >
  保真改写科研段落：只编辑给定 Word 中编号（E01—E08）且黄色高亮定位的表达，去除 AI 套话、
  无效重复、机械结构与拔高，同时逐条保护事实、数值、单位、样本量、术语、方法方向、引文归属、
  证据关系与论断力度。核心保证：每段产出可直接粘贴替换稿 + 保真核对表，所有保护点以
  locator + 逐字 quote 溯源到原 Word，未编号段落只读、锁定范围与数字/引文可由脚本程序校验。
  适用于“编辑已圈定段落、交付逐段替换稿”的科研写作改写任务。
version: 2.0.0
---

# 科研写作｜保真改写（faithful-rewrite）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“保真改写引擎”：把每一处编号段落改得真正更好，而不是只删套话、
换近义词或凭空补写。改写必须与原文在事实、条件、引文落点、证据关系、论断力度上等义。

- **何时使用**：`/input/case.json` 的任务属于“编辑已圈定段落”的科研写作改写，目标是产出
  逐段可直接替换的成稿 + 保真核对表时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、要求重写全文而非圈定段落的任务。
- **相对基础 Agent 的增益**：docx 黄色高亮定位、保护点账本（数值/单位/样本量/引文/强度词）、
  锁定范围校验、论断升级检测（计划→已完成、描述→因果）、逐段保真核对表、改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（case_id、output_contract、逐案说明）与 `/input/task.md`（题目、
  评分与运行约定）；若存在 `/input/common/output-requirements.md`、`task-instruction.txt`，一并读取。
- 科研材料为 .docx，可能在 `/input/` 或 `/input/materials/` 子目录；**用脚本真实解析 docx**
  （`zipfile` + XML，取 `word/document.xml` 正文、`w:highlight`/`w:shd` 黄色高亮），
  不依据文件名或领域标签补造内容。
- 目标段 = 段落内第一个 `E0X` 编号标记（排除 `E01—E08` 这类范围写法）；黄色高亮 = 需处理的
  具体表达，可在对应段内调整衔接。**未编号段落不在编辑范围，只读，不回填、不重写。**
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段（详见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用输入目录名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认
  `case_id`、`result`、`evidence`、`status`、`uncertainties`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，
  与完成度一致，不得虚标 `complete`；
- `sources`：材料路径 + SHA-256；`uncertainty`/`pending_human`：无法确认、冲突、需人工复核项；
- `change_log`：每次改动的 ts/step/note；`deliverable`/`fact_source_map`/`version_limits` 附加字段。

主产物写 `/app/output/rewrite.md`，每段固定四块：`原文（锁定，只读）`、`改写后（可直接替换）`、
`改写要点`、`保真核对`（事实与数值 / 术语与定义 / 方法方向 / 引文与归属 / 论断强度 / 范围例外 /
状态）。`result` 字段同时承载逐段结构化数据（原文、替换稿、核对表、状态），供程序与人工双查。

## 4. 执行流程（预算 900 秒 / 64 次模型请求）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得
编造事实、数值或引文。**

- **Step 0 骨架与索引**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md` 及 common 文件；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json` 与 `/app/output/result.json`
  （status=partial）。空输入/坏 JSON 自动降级，不崩溃。

- **Step 1 诊断与保护点**（3–15 分钟，约 10–16 次请求）
  逐段读 `material_index.json` 的 `targets`：对照黄色高亮定位的“具体表达”诊断 AI 式问题
  （套话/无效重复/机械结构/拔高），区分“可删的重复”与“必要的复现”；把数值、单位、样本量、
  引文、强度词、否定范围、计划/待验证状态记为保护点（每条 locator + 逐字 quote），冲突与
  缺口写回 `conflicts`/`gaps`。

- **Step 2 逐段改写**（15–35 分钟，约 16–22 次请求）
  写 `/app/output/rewrite.md`：每段交付可直接粘贴替换稿。只动编号段；所有保护点逐字保留；
  计划/方案/示例不写成已完成，描述性关系不写成因果，不新增数据或引文，不外推。缺证据标
  `[待确认]`，冲突标 `[冲突待确认]`，不硬填。

- **Step 3 保真审计**（35–42 分钟，约 6–9 次请求）
  执行
  `python3 scripts/main.py audit --index /app/work/material_index.json --draft /app/output/rewrite.md --work /app/work`
  按报告修正缺失段、空替换、数字/引文缺失、强度升级疑似项，直至 `pass=true` 或把残留风险
  如实写入核对表与 pending_human。

- **Step 4 收口**（42–50 分钟，约 4–6 次请求）
  执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  把审计报告合并回 result.json（诚实回填 sources/uncertainty/pending_human/change_log，
  仅当无悬空、无缺保护点、无升级疑似且产物已产出时才置 `complete`）；再执行
  `python3 scripts/main.py selfcheck`，通过后交付。留 5–10 分钟余量。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] rewrite.md 八个编号段齐全，每段“改写后”非空且可直接粘贴（R4 交付性）
- [ ] 每个数值/单位/样本量/引文/强度词可在 material_index 的保护点逐字回溯（R1/R2 保真）
- [ ] 计划/方案/示例未写成已完成，描述性关系未升级为因果，未新增数据或引文（重大错误零容忍）
- [ ] 黄色高亮表达已真正改善：删套话、压重复、破机械结构、去拔高，而非只换近义词（R3 去 AI 味）
- [ ] 未编号段落只读，未回填、未重写；术语与语气适配体裁与语言（R3 场景适配）
- [ ] 每段核对表对应原稿与改稿，待复核项与状态准确（R4 可核对性）
- [ ] 改动留痕（change_log 记录每次修改）；冲突/缺证据已写入 uncertainty/pending_human
- [ ] `python3 scripts/main.py selfcheck` 退出码 0

完整清单（含逐项处置动作）见 `references/checklist.md`；schema 见 `references/conventions.md`。

## 6. 降级策略

- 缺 docx 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 黄色高亮缺失：把整段作为最小编辑单元，按“AI 式问题”人工/模型定位，标注 `[高亮缺失]`。
- 编号缺失/多余：按实际发现的 E0X 交付，缺口写入 `gaps` 与 uncertainties，status=partial。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 缺全文/引文元数据：仅用给定内容，缺失字段写 `unknown`，不杜撰 DOI、作者、年份。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`/change_log。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + docx 解析 + 材料索引 |
| `scripts/main.py audit` | Step 3 保真审计（数字/引文/强度词/锁定范围） |
| `scripts/main.py merge` | Step 4 合并审计报告，诚实回填 status/uncertainty |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |
| `scripts/selftest.py` | 独立自检入口，等价于 `main.py selfcheck` |

详见 `references/conventions.md`（schema 与字段语义）、`references/checklist.md`（评分映射清单）。
