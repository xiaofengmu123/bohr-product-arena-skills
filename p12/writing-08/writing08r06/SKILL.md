---
name: bilingual-termbase-builder
description: >
  在给定领域材料（文献短摘录、来源卡、旧术语表、变更请求）上建设中英术语库并完成
  审计、建表与维护。核心保证：每条术语（稳定 ID、中英文、子方向、定义、使用边界、
  别名）都通过 [E:证据ID] 溯源到 sources.json 来源 + locator + 逐字 quote；无法确认的
  条目进入待补证表并写明原因；重复词形只凭依据合并、不静默删除；计划、证据映射与归并
  决策沉淀为 plan.json / merge_model.json / material_manifest.json 三个可复核中间表示。
  适用于科研写作的中英术语库建设类任务：建得准、引得对、改得动、查得回。
version: 2.0.0
---

# 中英术语库建设（traceable bilingual terminology building）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"事实可追溯的术语库建设引擎"：只在给定材料内取事实，逐条标注来源
与逐字引文，产出可复核、可维护的中英术语表、待补证表与逐项问题。

- **何时使用**：当 `/input/case.json` 的任务属于术语库的**审计（C01）/ 建表（C02）/ 维护（C03）**，
  且目标是产出可回溯、可维护的双语术语产物时触发。
- **不使用**：纯问答、无材料凭空写词表、与术语库建设无关的通用任务。
- **相对基础 Agent 的增益**：稳定 ID 与归并去向、证据映射（locator + 逐字 quote）、
  计划/证据/归并三份中间表示、缺项与冲突显式标注、改动全程留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与约束）与 `/input/task.md`
  （题目与运行约定）；维护案例另读 `change-requests.json`。
- 材料按题面提供，可能在 `/input/` 或 `/input/materials/` 子目录；PDF 用 `pdftotext`/渲染/OCR
  真实解析，图片表格用 OCR/渲染工具，**不依据文件名或领域标签补造数据**。
- 来源卡与 `sources.json` 是同一材料的阅读版与结构化版，**不重复计数**。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全字段 +
固定附加字段。output_contract 以 case.json 为准；未定义时默认 7 字段：
`terms / pending / sources_library / evidence / changes / run_log / summary`（磁盘文件分别为
`terms.json / pending.json / sources.json / evidence.json / changes.json / run-log.json / summary.md`）。

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：证据溯源表（term_id → evidence_id → source_id + locator + 逐字 quote）；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工决断项；
- `change_log`：每次改动的 ts/step/note；另有 `errors` / `degradations`。

术语表条目：稳定 ID、中英文、子方向、简要定义、使用边界、别名、证据 ID、收录状态
（`collected/pending/merged/rejected`，评审状态 `review_status` 单独记录）。无法确认的条目进
`pending.json` 并写明 `reason` 与 `action`；合并写入 `changes.json` 并记录前后值与依据。
完整 schema 见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求；参考套件另限每案例 40 步 / 20 分钟，取更严者）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与中间表示，之后只做增量改进；任何阶段
不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_manifest.json`、`plan.json`、`merge_model.json` 与
  `/app/output/result.json`（status=partial）。空输入自动降级为 `insufficient_evidence`。

- **Step 1 计划与候选整理**（3–12 分钟，约 8–14 次请求）
  读材料，按 C01 审计 / C02 建表 / C03 维护确定 `plan.json`：领域、数量目标、概念候选、
  待核项；对重复词形在 `merge_model.json` 里写 canonical/merged/依据。quote 必须是材料原文字串，
  取不到标 `[无法解析]`。

- **Step 2 读证据、核对概念、写表**（12–30 分钟，约 15–25 次请求）
  逐条核对中英对应与使用边界，写 `/app/output/terms.json`、`pending.json`、`sources.json`、
  `evidence.json`（每条含 locator + 逐字 quote + read_status）；缺项标 `[缺失]/[待确认]`，不硬填。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --output /app/output --work /app/work` 与
  `python3 scripts/main.py check --output /app/output --work /app/work`；
  按报告修正悬空来源/引用、缺 locator/quote、重复 ID、缺 reason/action、缺 before/after。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  汇总产物，执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  回填 sources/uncertainty/pending_human，status 由 partial 提升为 complete 当且仅当
  evidence 与 check 双过且 7 类产物齐备；写 `run-log.json` 与 `summary.md`；手工补
  pending_human；留 5–10 分钟余量。最终执行 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度，脚本项自动校验）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 每个 collected 术语有稳定 ID、中英文、子方向、定义、使用边界、别名、证据 ID、收录状态
- [ ] 每条证据 locator + 逐字 quote 来自材料原文，read_status 取值合法
- [ ] 每个 evidence_ids/source_id 无悬空、无重复 ID；孤立证据已处理
- [ ] 待补证条目有 reason+action；合并条目有 before/after+依据；无静默删除
- [ ] 摘要与术语表、正文与证据、方法与步骤无冲突；待核清单已输出
- [ ] 改动留痕（change_log 记录每次修改），run-log 有执行步骤
- [ ] 未确认/冲突/缺软件/缺数据已写入 uncertainty/pending_human 与 degradations，无编造

完整清单与降级处置见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI/卷期/页码。
- 材料冲突：并列各方 + 来源，标 `source_conflict`，写入 uncertainty；需取舍时显式声明依据。
- 来源卡与 sources.json 重复：只计一次；未提供/未读/访问失败/概念不对应分别记
  `missing / unread / access_failed / concept_mismatch`。
- 材料超长/格式不认识：按可用部分产出 partial，说明未处理部分及原因。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + plan/merge/manifest 中间表示 |
| `scripts/main.py evidence` | Step 3 术语→证据→来源闭环校验（locator+quote） |
| `scripts/main.py check` | Step 3 七类产物齐备 / ID 稳定 / 关联无悬空 |
| `scripts/main.py merge` | Step 4 合并报告回 result.json，自动回填 sources/uncertainty |
| `scripts/selftest.py` | 最小夹具自检（正常/空输入/坏 JSON），退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
