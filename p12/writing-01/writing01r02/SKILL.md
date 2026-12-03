---
name: academic-paper-writing
description: >
  在给定科研材料（事实底稿、实验记录、图表、参考文献）上完成学术论文的生成、改写、校对、
  格式、引用、双语或结构化写作，并保证每个数值/单位/样本量/图注/关键结论都能以 [S:claim_id]
  溯源到材料索引中的 locator + 逐字 quote，每条 [C:ref_id] 真正支撑所在句且可回溯。
  本 Skill 的独有保证是“时间预算 + 早落盘”：严格按 900 秒 / 64 次请求的阶段预算推进，
  前 3 分钟先落盘一版合法的 partial 结果骨架，之后每个阶段只做增量提交，任何时刻进程中断，
  /app/output/result.json 都保持合法、诚实、可复核。适用于学术写作类任务：写得实、引得对、
  全得起来、改得动。
version: 3.0.0
---

# 学术论文写作（事实可追溯 + 时间预算早落盘）

## 1. 角色与何时使用

把通用模型约束为“事实可追溯、按预算增量推进的学术写作引擎”：只在给定科研材料内取事实，
逐条标注来源与引用，产出可编辑、可逐条复核的章节稿，并保证结果文件在任何时刻都合法。

- **何时使用**：`/input/case.json` 的任务属于学术论文写作的生成/改写/校对/格式/引用/双语/
  结构化写作，且目标产出是可编辑学术产物时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与学术写作无关的通用任务。
- **相对基础 Agent 的增益**：材料索引、证据映射表（locator + 逐字 quote）、论断-引用绑定、
  章节缺项检测、一致性复核回路、时间预算台账与阶段 checkpoint 留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料清单与约束）与
  `/input/task.md`（题目与评分/运行约定）。**不假设固定文件名/键名**，扫描 `/input/`
  及其子目录（排除 work/output），单文件 >2MB 跳过并记录。
- 科研材料按题面提供；PDF 需真实解析（`pdftotext`/渲染/OCR），图片表格用 OCR/渲染。
  **不依据文件名或领域标签补造数据**；取不到就标 `[无法解析]`。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **case.json 的 `output_contract`
全部字段（原样回填，不改名、不删未知键；缺值给 `null`/`[]`）** + 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用 `case-unknown`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每条事实/引用的来源（`claim_id` + locator + 逐字 quote + source_file + ref_ids）；
- `uncertainty`：无法确认、冲突、缺失、`[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]`/`[待核]` 项；
- `pending_human`：需人工确认/补充的项；`change_log`：每次改动的 ts/step/note；`errors`/`degradations`。

主稿件写 `/app/output/manuscript.md`（保留章节层级、图注编号、引用格式），要求 docx/xlsx/pptx
时另渲染真实 PDF/PNG 预览供检查。**标记约定**：每个事实性断言用 `[S:claim_id]` 标来源，
每条引用用 `[C:ref_id]` 标引用；`claim_id` 与 `ref_id` 是**裸标识符**（如 `1`、`fig2-note`、
`smith2020`），与 `material_index.json` 中的 `claim_id`/`ref_id` 一一对应。文末参考文献区用
`[C:ref_id] 作者. 题目. 期刊 年份;卷(期):页. DOI` 定义每条文献。完整 schema 见
`references/conventions.md`。

## 4. 执行流程（总预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则 1（早落盘）：前 3 分钟内必须执行 `main.py init`，落盘 result.json 骨架 +
material_index.json + budget_ledger.json，之后只做增量改进。**
**硬规则 2（诚实状态）：status 是“最大有效前缀”，任何阶段不得虚标 complete，不得编造数据。**

阶段预算（`main.py plan` 可打印；每秒用 `main.py budget` 自查，超预算立即收口）：

| 阶段 | 时间窗口 | 请求预算 | 输入 → 输出 | 退出条件 |
|-|-|-|-|-|
| 0 骨架落盘 | 0–3 min | 3–7 | `/input` → result.json 骨架 + material_index + budget_ledger | status 诚实、契约字段齐备 |
| 1 材料索引与证据 | 3–6 min | 8–14 | 逐材料 → claims（locator+逐字 quote）、citations、conflicts/gaps | 关键数值/引用可回溯或显式标 `[缺失]`/`[无法解析]` |
| 2 撰写稿件 | 6–11 min | 18–25 | 索引 → `manuscript.md` 完整章节稿，事实挂 `[S:]`/`[C:]` | 章节稿而非提纲；无裸数字；引文区有定义 |
| 3 一致性复核 | 11–13 min | 6–9 | 稿件 → evidence/check 报告，修正悬空与冲突 | 无悬空 `[S:]`/`[C:]`；图/表编号连续 |
| 4 收口交付 | 13–14 min | 3–6 | 报告 → merge 回填 sources/uncertainty，补 pending_human，预览 | status 与完成度一致；change_log 完整 |
| 余量 | 14–15 min | 0–3 | 只做收尾与失败兜底 | 留 ≥60 秒应对中断 |

执行要点：

- **Step 0（骨架，0–3 min）**：读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`。
  空输入自动降级为 `insufficient_evidence`，坏 JSON 自动降级为 `input_error` 并继续。
- **Step 1（证据，3–6 min）**：逐材料读取，抽取关键断言、数值、单位、样本量、图注、文献条目，
  写回 `material_index.json` 的 `claims`（每条含 locator + 逐字 quote）与 `citations`；
  记录 `conflicts` 与 `gaps`。quote 必须是材料原文字串，取不到就标 `[无法解析]`。
- **Step 2（成稿，6–11 min）**：按 output_contract 与学科模板写 `manuscript.md`；每个事实/
  数字/引用挂 `[S:]`/`[C:]`；缺项标 `[缺失]` 或 `[待确认]`，不硬填。
- **Step 3（复核，11–13 min）**：执行
  `python3 scripts/main.py evidence --draft /app/output/manuscript.md --index /app/work/material_index.json --work /app/work`
  与
  `python3 scripts/main.py check --draft /app/output/manuscript.md --index /app/work/material_index.json --work /app/work`
  按报告修正悬空来源/引用、缺 locator/quote、缺项、图表编号冲突。
- **Step 4（收口，13–14 min）**：每阶段结束用 `main.py checkpoint --step <name> --note <...> --requests <n>`
  提交增量；执行 `main.py merge --result /app/output/result.json --work /app/work` 回填
  sources/uncertainty 并收敛 status（complete 当且仅当 deliverable 已产出、无悬空、无缺 trace、
  无材料缺口）；补 pending_human；渲染预览；最后 `python3 scripts/selftest.py` 通过后交付。

## 5. 自检清单（逐条对应评分维度）

- [ ] `result.json` 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log（实际效果-可核验性）
- [ ] 稿件是完整可编辑章节稿，不是提纲、写作建议或素材堆叠（实际效果-完成度）
- [ ] 每个数值/单位/样本量/显著性/图注/作者/年份/期刊/DOI 可在 material_index 或文献条目回溯，无裸数字（实际效果-正确性）
- [ ] 每条 claim 有 locator + 逐字 quote；每条 `[C:ref_id]` 在文末定义且支撑所在句，无装饰性、无错配（创新增益）
- [ ] 关键章节、图表、参考文献、声明字段齐备，缺项已显式标注 `[缺失]`（实际效果-完整性）
- [ ] 摘要与结果、正文与图注、方法与步骤无冲突；待核清单已输出（实际效果-正确性）
- [ ] 每次改动经 checkpoint 留痕（change_log 记录 ts/step/note）（使用增益-可验证性）
- [ ] 未确认/冲突/缺软件/缺数据已如实写入 uncertainty/pending_human 与 limitations，无编造（可靠体验）
- [ ] 阶段预算未超支；`main.py budget` 无“超预算”告警（本包独有：时间预算早落盘）

完整清单与逐项处置见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

规则：**缺什么标什么，绝不编造。** 无法产出部分写 `partial`，在 uncertainty/change_log 说明 limitations。

| 情况 | 处置 |
|-|-|
| PDF/OCR 解析失败 | 换用可用工具（pdftotext/渲染/OCR）；失败标 `[无法解析]`，不凭文件名/标签补内容 |
| 图表缺图注 | 图注标 `[缺失]`，正文相应描述标 `[待确认]`，计入 uncertainty |
| 文献取不到全文 | 仅用给定元数据引用；缺失字段写 `unknown`，禁止补 DOI |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 材料超长 | 按可用部分产出 partial，说明未处理部分及原因 |
| 引用格式不认识 | 统一为 `[C:ref_id] 作者. 题目. 期刊 年份;卷(期):页. DOI` 最小可核格式 |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，失败原因如实写入 errors |
| 输入为空/坏 JSON/坏编码 | 脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`） |

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（早落盘硬规则） |
| `scripts/main.py plan` / `budget` | 阶段预算计划 / 剩余时间与请求用量告警 |
| `scripts/main.py checkpoint` | 阶段结束增量提交（ts/step/note + 请求计数） |
| `scripts/main.py evidence` | 证据溯源校验（[S:]/[C:] 悬空 + locator/quote） |
| `scripts/main.py check` | 章节/图表编号/待核标记一致性检查 |
| `scripts/main.py merge` | 收口：回填 sources/uncertainty，收敛 status |
| `scripts/selftest.py` | 最小夹具自检（空输入/坏 JSON/完整链路），退出码 0 为通过 |

详见 `references/conventions.md`（schema）与 `references/checklist.md`（清单与降级）。
