---
name: bilingual-terminology-library
description: >
  在给定离线科研材料上建设中英术语库：抽取候选术语、核对原文用法与中英概念对应、
  归并重复词形、维护旧表，产出可回查的 terms/pending/sources/evidence/changes/
  run-log/summary 七件产物与 result.json。每条术语含稳定 ID、中英、子方向、定义、
  使用边界、别名、证据 ID、收录状态；每条证据含文献标识、逐字短引文与定位。
  无法确认或冲突的条目一律进待补证表并说明原因，绝不编造。适用于术语库建设与维护任务
  （C01 审表、C02 建表、C03 维护）。
version: 1.0.0
---

# 中英术语库建设（traceable bilingual terminology library）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"可溯源的术语库建设引擎"：只在给定离线材料内取事实，逐条挂证据，
产出可逐项复核、可持续维护的中英术语库。

- **何时使用**：`/input/case.json` 的任务属于术语积累/核对/归并/维护，目标是产出术语表、
  待补证表、来源与证据、变更与运行记录时触发。覆盖 C01（审旧表）、C02（从文献建新表）、
  C03（按变更请求维护旧表）。
- **不使用**：无材料的凭空写作、纯问答、与术语库无关的通用任务。
- **相对基础 Agent 的增益**：材料索引 + 逐字 quote 溯源、术语↔证据↔来源三向对齐、归并留痕、
  待补证分流、前 3 分钟早落盘（崩溃也留合法 partial 产物）、自动化交叉校验。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与约束）与
  `/input/task.md`（题目与评分/运行约定）。
- 科研材料按题面提供，可能在 `/input/` 或 `/input/materials/` 子目录；路径相对相应 input.json。
  PDF 需真实解析（`pdftotext`/渲染/OCR），图片表格用 OCR/渲染，**不依据文件名或领域标签补数据**。
- 读取状态四值：`read`（已读）、`unread`（已有未读）、`missing`（未提供）、`access_failed`（访问失败）；
  概念确实不对应记 `concept_mismatch`。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径调用，路径参数命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段（详见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：默认 `terms`、`pending`、`sources`、`evidence`、`changes`、`run_log`、
  `summary`，值为产物相对路径；case.json 显式声明时以声明为准，未知键不删不改名；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `source_map`：每条术语→证据→来源的溯源列表（`term_id/evidence_id/source_id/locator/quote`），
  即题面所称 sources 溯源，为避免与 sources.json 产物键重名而命名 source_map；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 ts/step/action/note。

七个产物（相对 result.json 同目录）：

- `terms.json`：稳定 `term_id`、zh/en、sub_field、definition、usage_boundary、aliases、
  evidence_ids、source_ids、status（collected/pending/merged/rejected）；
- `pending.json`：`pending_id`、reason（missing/unread/access_failed/concept_mismatch/
  insufficient_evidence/conflict/unverified）、detail、next_action；
- `sources.json`：文献标识、作者/年份/期刊/卷期/页/DOI（缺写 unknown）、file、reading_scope、status、sha256；
- `evidence.json`：evidence_id、source_id、locator、逐字 quote、reading_range、term_ids；
- `changes.json`：add/merge/update/reject/revise，归并必须给 before/after 与依据；
- `run-log.json`：steps/errors/degradations/runtime；
- `summary.md`：范围、完成度、待补证与 limitations。

完整 schema 见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架、材料索引与七个产物骨架，之后只做增量改进；
任何阶段不得编造数据、不得为凑数量目标造术语。**

- **Step 0 读取与早落盘**（0–180s，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`。
  产出 `/app/work/material_index.json`、`/app/work/contract_meta.json`、`/app/output/result.json`
  （status=partial 或 insufficient_evidence/input_error）及七个产物空骨架。空输入自动降级。

- **Step 1 材料索引与证据抽取**（180–540s，约 14–20 次请求）
  逐材料读取，抽取候选术语、原文用法、中英对应、关键数值/单位/样本量/图注、文献条目，
  写回 `material_index.json` 的 `sources`（每条含 locator + 逐字 quote）与 `claims`；记录
  `conflicts` 与 `gaps`。quote 必须是材料原文字串，取不到标 `[无法解析]`。

- **Step 2 建表/审表/维护**（540–720s，约 15–22 次请求）
  按 case 类型填七个产物：C01 核对旧表逐项输出问题与修订依据；C02 从文献语境定规范表达、
  概念边界、证据关联并标实际搜集范围；C03 保留原始版本与稳定 ID，按 change-requests 输出
  新版本与 changes.json。缺证进 pending，不硬填。离线建表不得声称完成联网检索。

- **Step 3 一致性复核**（720–810s，约 8–10 次请求）
  执行 `python3 scripts/main.py evidence --output /app/output --work /app/work`，
  再执行 `python3 scripts/main.py check --output /app/output \
  --result /app/output/result.json --work /app/work`。
  按报告修正悬空 ID、缺 quote/locator、缺字段、归并缺 before/after、孤立证据。

- **Step 4 收口**（810–900s，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并 evidence/check 报告回 result.json（自动回填 source_map/uncertainty/pending_human，
  状态仅当无 error、七产物齐备且有正式内容才提升为 complete）；手工补 pending_human 与
  limitations；留余量。最终 `python3 scripts/main.py selfcheck` 通过后交付。

时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/source_map/uncertainty/pending_human/change_log
- [ ] 七个产物均存在且为合法 JSON / 非空 Markdown；status 诚实不虚标 complete
- [ ] 每条术语含稳定 ID、zh/en/definition/usage_boundary/aliases/evidence_ids/status，定义来自证据非关键词出现即定义
- [ ] 每条术语 evidence_ids 非空且解析到 evidence.json；每条 evidence 有 source_id + locator + 逐字 quote
- [ ] 每条 source 状态（read/unread/missing/access_failed/concept_mismatch）与实际一致，DOI 缺写 unknown
- [ ] 归并重复词形有 before/after 与依据；保留原始版本与稳定 ID；无悬空/孤立引用
- [ ] 待补证表逐项给出 reason 与下一步；changes.json 记录合并去向与前后值
- [ ] summary.md 说明范围、完成度、未完成部分与 limitations；run-log 记录执行条件与实际工具
- [ ] 未确认/冲突/缺全文/缺数据如实写入 uncertainty/pending_human，无编造
- [ ] `change_log` 从骨架到成稿留痕；声称增益时有同预算基础 Agent 对照

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败标 `[无法解析]`，不凭文件名或标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，pending_human 说明全文缺失影响，不杜撰 DOI。
- 来源未提供/未读/访问失败：分别记 `missing`/`unread`/`access_failed`，进 pending 并说明原因。
- 概念不对应：记 `concept_mismatch` 进 pending，不得强行对应。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；取舍显式声明依据。
- 归并依据不足：暂不归并，两方并列标 `[待确认]`。
- 材料超长 / 格式不认识：按可用部分产出 partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`/`degradations`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 早落盘：result.json 骨架 + 材料索引 + 七个产物骨架 |
| `scripts/main.py evidence` | Step 3 引用完整性校验（术语↔证据↔来源，locator+quote） |
| `scripts/main.py check` | Step 3 输出契约完整性与一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告回 result.json，回填 source_map/uncertainty |
| `scripts/selftest.py` | 最小夹具自检（空输入/坏 JSON/全流程），退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
