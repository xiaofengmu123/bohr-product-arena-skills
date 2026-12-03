---
name: bilingual-terminology
description: >
  在给定科研材料上建设与维护中英专业术语库：提取候选术语、核对中英概念对应、归并重复词形、
  给出定义与使用边界，并为每条术语挂载可回溯的逐字引文证据；同时覆盖 C01 旧表审校、
  C02 从文献建表、C03 按变更请求维护三种业务。产出 terms/pending/sources/evidence/
  changes/run-log/summary 与 result.json。证据不足时进入待补证表，绝不编造术语或引文。
version: 2.0.0
---

# 中英专业术语库建设（traceable bilingual terminology）

## 1. 角色与何时使用

本 Skill 把 Agent 约束为“可追溯的术语库建设引擎”：只在给定材料内取术语，逐条核对中英概念
对应并挂载 locator + 逐字 quote 的证据，产出可回查、可维护、可复核的术语表。

- **何时使用**：`/input/case.json` 属于中英术语的建表 / 审校 / 维护任务时触发；C01/C02/C03
  三种案例都必须覆盖，判定见 §4。
- **不使用**：纯文献检索、无材料凭空造词、与术语库无关的通用任务。
- **相对基础 Agent 的增益**：证据三向闭合（term↔evidence↔source）、逐字引文溯源、重复词形
  归并留痕、概念不对应（concept_mismatch）识别、待补证表、先落骨架再增量。

## 2. 输入契约

- 运行时读取 `/input/case.json`（案例说明、output_contract、材料清单与约束）与 `/input/task.md`；
  材料在 `/input/` 或 `/input/materials/` 子目录，**不假设固定文件名**，用
  `scripts/main.py init` 自动发现。
- 来源卡与 `sources.json` 是同一材料的阅读版/结构化版，不得重复计数；读取状态只允许
  `read / unread / missing / access_failed / concept_mismatch`。
- 离线运行：不得联网检索，不得凭文件名或领域标签补写数据。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录用相对路径 `scripts/main.py` 调用，路径由参数传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，含 `case_id` + output_contract 全部字段（七个产物）+ 附加字段：
`status / sources / uncertainty / pending_human / change_log / errors / degradations / runtime`。

七个产物（字段口径见 `references/conventions.md`）：

| 产物 | 最低内容 |
|---|---|
| `terms.json` | 稳定 ID、中英文、子方向、定义、使用边界、别名、evidence_ids、status(`collected` 等)、review_status |
| `pending.json` | 待补证条目 + `reason`(missing/unread/access_failed/concept_mismatch/insufficient_evidence/disputed) + next_action |
| `sources.json` | 文献标识、title/authors/year/journal、DOI(缺失写 `unknown`)、阅读范围 reading_scope、status |
| `evidence.json` | 文献标识、真实原文短引文 quote、具体 locator、实际阅读范围、term_ids 关联 |
| `changes.json` | 修改前后 before/after、修改依据 reason、合并去向、稳定 ID |
| `run-log.json` | 公开输入、执行条件、实际工具、步骤 steps、未完成 unfinished |
| `summary.md` | 可读摘要：范围、结果、待补证、限制 |

- `status ∈ complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
  七产物齐备、无悬空引用、无一致性错误时才能 `complete`。
- `collected` 表示整理者收录，评审状态单独记 `review_status`，两者不得混淆。

## 4. 执行流程（预算 900 秒 / 64 次请求，单次 ≤16384 token）

**硬规则：前 3 分钟先落盘 result.json 骨架，之后只做增量改进；任何阶段不得编造术语或引文。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/contract_meta.json`、`material_index.json`、`/app/output/result.json`
  （status=partial）。空输入自动降级 `insufficient_evidence`，坏 JSON 降级 `input_error`。

- **Step 1 材料索引与候选提取**（3–15 分钟，约 10–20 次请求）
  逐材料读取，抽取候选术语、概念用法、中英对应与重复词形，写回 `material_index.json` 的
  `claims`（每条含 locator + 逐字 quote）与 `conflicts`/`gaps`。quote 必须为材料原文字串，
  取不到标 `[无法解析]`。

- **Step 2 核对概念并成表**（15–30 分钟，约 15–25 次请求）
  按 case_type 执行业务并落盘七产物：
  - **C01 审校**：核对旧表，合并重复词形、标 concept_mismatch、修订定义，写入 changes.json。
  - **C02 建表**：从 brief + 来源卡自定规范表达、概念边界与证据关联，产出新表；不得为凑数量编造。
  - **C03 维护**：按 change-requests 补证/合并/修订，保留原始版本与稳定 ID，记录 before/after。
  缺项标 `[缺失]` 或 `[待确认]`，无法确认的条目进 pending.json 并写 reason。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --output /app/output --work /app/work`，
  再执行 `python3 scripts/main.py check --output /app/output --work /app/work`；
  按报告修正悬空引用、缺 locator/quote、缺 reason、编号冲突。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --output /app/output --work /app/work`
  回填 sources/uncertainty/change_log 并定状态；补 pending_human，执行
  `python3 scripts/main.py selfcheck` 通过后交付，留 5–10 分钟余量。

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 合法可读，含 case_id + 七产物字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 术语表是成表（有定义/边界/状态），不是关键词堆叠或提纲
- [ ] 每个术语的中英对应、定义、边界可回查；每条 term 有 evidence_ids（pending/deprecated 除外）
- [ ] 每条 evidence 有 locator + 逐字 quote，quote 为材料原文；source_id/term_id 均闭合
- [ ] 每条 source 有 title/authors/year；DOI 缺失写 `unknown`，不杜撰；reading_scope 如实
- [ ] 重复词形合并有 reason 与去向；关键词出现不等于定义；无概念不对应混入正式表
- [ ] C01/C03 保留原始版本与稳定 ID，changes.json 记 before/after 与依据
- [ ] 待补证/缺失/冲突已写 pending.json 或 uncertainty/pending_human，无编造
- [ ] change_log 从骨架到成稿每次改动留痕（ts/step/note）；run-log 记录执行条件与未完成部分
- [ ] `python3 scripts/main.py selfcheck` 退出码 0（空输入/坏 JSON/全流程三路通过）

## 6. 降级策略

- 材料缺失/读取失败：状态如实标 `missing/access_failed`，条目进 pending 并写 reason，不补写。
- 文献无全文：仅用给定元数据引用，缺失字段写 `unknown`，禁止杜撰 DOI/卷期。
- 中英概念不对应或两来源冲突：进 pending 或并列各方+来源标 `[冲突待确认]`，需取舍时声明依据。
- 坏 JSON/坏编码/超 2MB 材料：脚本容错跳过并记录到 errors/degradations，不崩溃。
- 脚本失败：保留已落盘骨架，手工补字段，失败原因如实写 errors。
- 网络不可用：不声称完成联网检索，只基于离线材料产出。

## 7. 脚本调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 输入发现 |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote+三向闭合） |
| `scripts/main.py check` | Step 3 七产物/编号/状态/变更一致性 |
| `scripts/main.py merge` | Step 4 合并报告回 result.json，自动回填与定状态 |
| `scripts/main.py selfcheck` / `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

字段 schema、状态枚举与评分映射见 `references/conventions.md`。
