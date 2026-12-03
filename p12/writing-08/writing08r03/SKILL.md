---
name: bilingual-term-library
description: >
  在给定科研材料（旧表、来源卡、文献条目、变更请求）上建设中英专业术语库，并完成核对、
  建表与维护三环节。核心保证：每条术语都有稳定 ID、中英文、子方向、定义、使用边界、别名，
  并绑定逐字引文（locator + quote）证据；无法确认的条目进入待补证表并写明原因；归并、修订
  全程留痕（changes.json）；同输入两次运行产物一致。适用领域不限，默认面向"多孔材料的气体
  吸附与孔结构表征"，可替换为申报冻结的其他领域。
version: 2.0.0
---

# 中英术语库建设（evidence-traced bilingual terminology）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"证据可追溯的术语库建设引擎"：只从给定材料取术语与证据，逐条标来源，
产出可逐条复核、可持续维护的中英术语库。

- **何时使用**：当 `/input/case.json` 的任务属于术语库的**建表（build）/ 核对（audit）/ 维护
  （maintain）**，且目标是产出可核查术语表时触发。
- **不使用**：纯文献检索、无材料凭空造词、仅问答、与术语库无关的通用写作。
- **相对基础 Agent 的增益**：材料索引、术语-证据-来源三向绑定、稳定 ID 与确定性排序、
  重复词形归并留痕、缺项检测、待补证表、逐条可复核。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料清单与约束）与 `/input/task.md`
  （题面与评分/运行约定）。
- 科研材料按题面提供，可能在 `/input/`、`/input/materials/`、`/input/source-cards/` 等子目录；
  常见文件：`existing-library.json`、`existing-evidence.json`、`sources.json`、`provenance.json`、
  `brief.json`、`change-requests.json`、`source-cards/*`。**不假设固定文件名**：脚本递归发现、
  按内容分类；PDF/图片需真实解析（pdftotext/渲染/OCR），不凭文件名或领域标签补造数据。
- 中间产物写 `/app/work/`；最终七项产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** + 固定
附加字段（schema 见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`/文件名，缺省 `unknown`；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认
  `terms`/`pending`/`sources`/`evidence`/`changes`/`run_log`/`summary`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每条来源的 `source_id`/`title`/`doi` 摘要；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 ts/step/note；另有 `errors`、`degradations`、`runtime`。

七项交付物均写 `/app/output/`：`terms.json`（术语表）、`pending.json`（待补证表）、`sources.json`
（来源）、`evidence.json`（逐条证据）、`changes.json`（变更留痕）、`run-log.json`（运行记录）、
`summary.md`（可读摘要）。每个事实性断言挂证据 ID；每条证据含**逐字 quote + locator**。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得
编造术语、定义、引文或 DOI。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`term_work.json` 种子与
  `/app/output/result.json`（status=partial）。空输入自动降级 `insufficient_evidence`；
  坏 case.json 降级 `input_error`。

- **Step 1 材料索引与证据抽取**（3–15 分钟，约 10–20 次请求）
  逐材料读取，抽取候选术语、定义、别名、使用边界与证据；写回 `/app/work/term_work.json` 的
  `terms`/`pending`/`sources`/`evidence`（**每条证据含 source_id + 逐字 quote + locator**）。
  quote 必须是材料原文字串，取不到标 `[无法解析]`；冲突写入 `notes` 或 `pending`。

- **Step 2 术语整理与装配**（15–30 分钟，约 15–25 次请求）
  按 output_contract 与 conventions.md 补全 term_work.json：规范表达、概念边界、别名归并
  （合并去向写 `changes`）；执行
  `python3 scripts/main.py assemble --work /app/work --output /app/output`
  产出七项交付物，脚本自动补发稳定 ID、解析交叉引用。

- **Step 3 证据与一致性复核**（30–40 分钟，约 8–12 次请求）
  执行
  `python3 scripts/main.py verify --work /app/work --output /app/output`，再执行
  `python3 scripts/main.py check --work /app/work --output /app/output`，
  按报告修正悬空来源/引用、缺 locator/quote、缺字段、缺 before/after、重复 ID。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work --output /app/output`
  合并报告回 result.json（自动回填 sources/uncertainty/status；无悬空、无缺 trace、无缺口且
  七项齐备才升 complete）；手工补 pending_human 与 limitations；留 5–10 分钟余量。最终执行
  `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核、同输入同输出"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 七项产物齐备，terms/pending/sources/evidence/changes/run-log/summary 字段符合 conventions.md
- [ ] 每条术语有稳定 ID、中英文、子方向、定义、使用边界、别名、证据 ID、收录状态
- [ ] 每条证据有 source_id + 逐字 quote + locator，且 quote 来自材料原文；无悬空、无孤儿、无装饰性引用
- [ ] 待补证表逐条写明 reason 与 missing；不硬凑数量目标
- [ ] 归并/修订写入 changes.json（含 before/after 与理由）；旧版本与稳定 ID 保留
- [ ] 同输入两次运行产物一致（脚本确定性；时间戳除外）
- [ ] 未确认/冲突/缺软件/缺数据已如实写入 uncertainty/pending_human 与 errors/degradations，无编造

完整清单与降级处置见 `references/checklist.md`；schema 见 `references/conventions.md`；
自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名/标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 概念不对应/证据不足：进待补证表并写明原因；材料间冲突并列各方 + 来源，标 `[冲突待确认]`。
- 来源卡与 sources.json 是同一材料的两形态，不重复计数；未提供=missing、已读=read、未读=unread、
  访问失败=access_failed，仅概念确实不对应才记 concept_mismatch。
- 材料超长/格式不认识/脚本失败：保留已落盘骨架，按可用部分产出 partial，如实记录到 errors/limitations。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 材料发现与骨架落盘 |
| `scripts/main.py assemble` | Step 2 由 term_work.json 装配七项产物 + 稳定 ID |
| `scripts/main.py verify` | Step 3 证据溯源校验（source/quote/locator/交叉引用） |
| `scripts/main.py check` | Step 3 一致性检查（ID、字段、before/after、缺口） |
| `scripts/main.py merge` | Step 4 合并报告、回填 sources/uncertainty、计算 status |
| `scripts/selftest.py` | 最小夹具自检（空输入/坏 JSON/完整流程/确定性），退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |
