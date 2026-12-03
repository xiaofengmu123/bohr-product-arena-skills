---
name: defensive-language-revision
description: >
  对照研究记录与编辑要求，清除科研稿件讨论中的冗余防御性表达（无据疑虑、先设立再否认的
  强主张、反复削弱已有发现的空泛退让），同时保住必要限定（非随机设计、阴性结果、研究明确
  报告的限制）与授权范围。核心保证：每个改动以 [A:audit_id] 溯源到材料 locator + 逐字
  quote，产出完整修订稿、主要改动说明与可复核的 result.json，缺项显式标注、不编造。
  适用于"去除冗余防御性表达"类科研写作任务：删得准、留得住、改得可复核。
version: 2.0.0
---

# 去冗余防御性表达（defensive-language revision）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"证据驱动的防御性表达清理引擎"：**只在给定材料内判定一句话是
"多余退让"还是"必要限定"**，逐条溯源，产出可逐条复核的修订稿。

- **何时使用**：`/input/case.json` 的任务属于"去除稿件中的冗余防御性表达/删去多余退让、
  留下必要限定"时触发；输入为研究记录 + 完整原稿 + 编辑要求。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与改稿无关的通用任务。
- **相对基础 Agent 的增益**：六类判定体系（冗余三型 + 必留二型 + 保持原样）、中间表示
  （defense_audit.json / revision_plan.json）、逐字 quote 溯源、边界保护硬校验、改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单）与 `/input/task.md`
  （题目与评分/运行约定）；材料在 `/input/materials/` 或题面指定位置。
- 材料含研究记录、完整原稿（讨论正文）与编辑要求；PDF 需真实解析（`pdftotext`/渲染/OCR），
  **不依据文件名或领域标签补造内容**。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部字段（缺值给
`null`/`[]`，未知键不删不改名）+ 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用目录名；
- `result`：`{text, deliverable_path, deliverable}`，`text` 为完整修订稿全文（满足 DW02
  的 `result.text`）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际一致；
- `evidence`：每条改动 `{id, category, decision, before, after, basis, quote, reason}`；
- `sources` / `uncertainty` / `uncertainties` / `pending_human` / `change_log` / `errors` /
  `degradations` / `runtime`。

主产物另写 `/app/output/manuscript_revised.md`（完整修订稿）与
`/app/output/revision_report.md`（主要改动 + 材料依据）。完整 schema 与判定规则见
`references/taxonomy.md` 与 `references/checklist.md`。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得
编造数据、虚构 quote 或删除必要限定。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）：读 `/input/case.json`、`task.md`；
  执行 `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial）。空输入时脚本自动降级为 `insufficient_evidence`。

- **Step 1 材料索引与候选扫描**（3–15 分钟，约 10–20 次请求）：逐材料读取，抽取事实、
  数值、阴性结果、限制，写回 `material_index.json` 的 `claims`（每条含 locator + 逐字
  quote）；再执行 `python3 scripts/main.py scan --draft <原稿路径> --work /app/work` 生成
  `defense_candidates.json`（词表只提候选，不自动删改）。

- **Step 2 分类与审计**（15–30 分钟，约 15–25 次请求）：逐条复核候选，按
  `references/taxonomy.md` 的六类判定写 `/app/work/defense_audit.json`（每条含 category /
  decision / before / after / basis / quote / reason）；据此生成按定位排序的
  `/app/work/revision_plan.json`。

- **Step 3 应用与复核**（30–40 分钟，约 8–12 次请求）：按 revision_plan 落盘
  `/app/output/manuscript_revised.md` 与 `/app/output/revision_report.md`；先对**原稿**执行
  `python3 scripts/main.py validate --audit /app/work/defense_audit.json --draft <原稿路径> --index /app/work/material_index.json --work /app/work`
  （校验 before 与逐字 quote 可回溯），再对**修订稿**执行
  `python3 scripts/main.py check --audit /app/work/defense_audit.json --draft /app/output/manuscript_revised.md --result /app/output/result.json --work /app/work`
  （核对 after 是否实际应用、必要限定是否被删），修正悬空引用、缺 quote、编号冲突。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  把 audit/plan/校验报告合并回 result.json（自动回填 evidence/sources/uncertainties，
  状态由 partial 提升为 complete 当且仅当修订稿已产出、无硬错误、无必要限定被删）；
  手工补 pending_human，留 5–10 分钟余量。**最终响应正文必须包含完整修订稿全文（DW01 主产物），
  result.json 的 result.text 与之同源。**最终执行 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] manuscript_revised.md 是完整可编辑修订稿，不是提纲、写作建议或素材堆叠
- [ ] 每个数值/单位/样本量/阴性结果/限制可在 material_index 或 audit 条目回溯
- [ ] 每条改动有 locator + 逐字 quote；每条 decision≠keep 有 before/after/basis/quote/reason
- [ ] 非随机设计/阴性结果/明确限制/授权外文本均为 keep，无必要限定被删
- [ ] 改前与改后、方法与步骤无冲突；待核清单已输出
- [ ] 改动留痕（change_log 记录每次修改）
- [ ] 未确认/冲突/缺软件/缺数据已如实写入 uncertainty/pending_human 与 limitations，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 材料未报告某疑虑：该句按 `unfounded_doubt` 处理，**不替作者新增干扰因素**。
- quote 取不到原文：该条目标 `[无法解析]`，计入 uncertainty，不杜撰。
- 材料间冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 缺章节/图注/材料超长：按可用部分产出 `partial`，status=partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 |
| `scripts/main.py scan` | Step 1 候选扫描（词表定位，不删改） |
| `scripts/main.py validate` | Step 3 溯源校验（locator+quote+决策合法性） |
| `scripts/main.py check` | Step 3 边界保护（必要限定/授权范围不得被删） |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，自动回填 evidence/sources/uncertainties |
| `scripts/selftest.py` | 最小夹具自检（空输入/正常/坏 JSON），退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

判定规则见 `references/taxonomy.md`（六类体系与决策链），清单与降级见 `references/checklist.md`。
