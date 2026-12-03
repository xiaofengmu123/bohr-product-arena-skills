---
name: bilingual-term-library
description: >-
  在给定科研材料上完成专业领域中英术语库的审计、建表与维护：每条术语带稳定 ID、中英文、
  子方向、简要定义、使用边界、别名、证据 ID 与收录状态；每条证据带文献标识、逐字短引文、
  具体位置与实际阅读范围；无法确认的条目进入待补证表并说明原因；重复词形仅在附合并依据时
  归并，合并前后值留痕。适用于科研写作类的中英术语积累、核验与维护任务。
version: 1.0.0
---

# 中英术语库建设（traceable bilingual terminology library）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"证据可追溯的术语库引擎"：只在给定科研材料内取候选术语，核对
原文用法与中英概念对应，归并重复表达，为每条术语产出可逐条复核的收录记录；无法确认的条目
显式进入待补证表并说明原因，绝不为了达到数量目标编造术语。

- **何时使用**：当 `/input/case.json` 属于中英术语库的审计（C01）、建表（C02）或维护（C03），
  且材料可离线读取时触发。
- **不使用**：纯联网检索、无材料的凭空建库、仅问答、与术语库无关的通用任务。
- **相对基础 Agent 的增益**：材料索引 + 逐字证据映射、术语↔证据↔来源三向对齐、重复词形
  归并留痕、待补证表与理由、稳定 ID 跨版本追踪、changes.json 前后值留痕、缺项显式标注。

## 2. 输入契约

- 运行时读取 `/input/case.json`（逐案说明、output_contract、材料清单与约束）与
  `/input/task.md`（公共题面与评分/运行约定）。
- 材料按题面放在 `/input/` 或其子目录（`source-cards/` 等），**先扫描再假设**：不依赖固定
  文件名/键名，递归发现全部文本材料；单文件 ≤2MB，超限跳过并记入 `degradations`。
- 文本按 `utf-8-sig → utf-8 → gb18030 → latin-1` 容错解码；坏 JSON 不崩溃，记入 `errors`。
- 按材料特征判定三种业务模式（只做路由提示，以 case.json 说明为准）：
  - **audit**（C01）：含旧表与旧证据 → 审计、补证、修订；
  - **build**（C02）：含概念主题与原始文献 → 从语境建新表；
  - **maintain**（C03）：含旧表与 `change-requests.json` → 有记录的补证、修订与扩充。
- 来源卡与 `sources.json` 是同一材料的阅读版与结构化版，**不能重复计数**；未提供记 `missing`、
  已有未读记 `unread`、访问失败记 `access_failed`、概念确实不对应才记 `concept_mismatch`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段**（未知键
不改名、不删除，缺失值给 `null`/`[]`）+ 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用输入目录名；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `deliverables`：主产物路径与是否已产出；`sources`：术语↔证据↔来源关联汇总；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 ts/step/note；`errors`/`degradations`/`runtime`。

同时产出任务要求的示范结构（`app/output/` 下）：

| 文件 | 最低内容 |
|-|-|
| `terms.json` | 稳定 `term_id`、`zh`/`en`、`subfield`、`definition_zh`/`definition_en`、`usage_boundary`、`aliases`、`evidence_ids`、`status` |
| `pending.json` | 候选词、无法确认的原因、关联证据与关联术语 |
| `sources.json` | 文献标识、语言、`reading_status`、`actual_reading_range`、DOI 缺失写 `unknown` |
| `evidence.json` | `evidence_id`、`source_id`、`locator`、逐字 `quote`、`term_ids` |
| `changes.json` | `change_id`、`term_id`、字段、`before`/`after`、依据、`merge_into`（归并去向） |
| `run-log.json` | 公开输入、原始输出、执行条件、实际工具、未完成部分 |
| `summary.md` | 可读摘要：范围、收录/待补证数量、修订与缺口、复核说明 |

`status` 表示整理者是否收录；**评审状态单独记录**，二者不混。结构检查通过不等于学术核验通过。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读取 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，deliverable 未产出）。空输入自动降级为 `insufficient_evidence`。

- **Step 1 材料索引与候选抽取**（3–15 分钟，约 10–20 次请求）
  逐材料读取，抽取候选术语、中英对应、定义、使用边界、别名与文献条目，写回
  `material_index.json` 的 `claims`（每条含 locator + 逐字 quote）与 `sources`；记录
  `conflicts` 与 `gaps`。quote 必须是材料原文字串，取不到就标 `[无法解析]`。

- **Step 2 产出正式表与待补证表**（15–30 分钟，约 15–25 次请求）
  按 `references/conventions.md` 的 schema 写 `terms.json`/`pending.json`/`sources.json`/
  `evidence.json`/`changes.json`/`run-log.json`/`summary.md`。每个定义、别名、边界都挂
  `evidence_ids`；缺项标 `[缺失]` 或 `[待确认]`，不硬填。重复词形归并写进 `changes.json`。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --draft /app/output --index /app/work/material_index.json --work /app/work`
  再执行 `python3 scripts/main.py check --draft /app/output --index /app/work/material_index.json --result /app/output/result.json --work /app/work`
  按报告修正悬空证据/来源/术语 ID、缺 locator/quote、待补证缺 reason、changes 缺前后值。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  标记 deliverables 已产出，执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并报告回 result.json（无悬空、无缺 trace、待补证齐 reason 且 deliverables 齐备才提升为
  complete）；手工补 `pending_human`，留 5–10 分钟余量。最终执行 `python3 scripts/selftest.py`
  或 `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 评分维度对齐（R01–R16 → 流程与自检项）

| 维度 | 分值 | 流程抓手 | 自检项 |
|-|-:|-|-|
| R01 任务完成度 | 15 | 三种模式全覆盖；产出 7 份结构产物 + result.json | A1–A3 |
| R02 结果正确性 | 15 | 逐字 quote + locator；中英对应以原文用法为准 | B1–B3 |
| R03 结果完整性 | 5 | 术语/待补证/来源/证据/changes/run-log/summary 齐备 | D1–D2 |
| R04 结果可核验性 | 5 | 稳定 ID + 证据 ID 关联 + 变化前后值 | A4、C1 |
| R05 质量增益 | 15 | 归并去重留痕、待补证理由、使用边界显式化 | B2、C2 |
| R06 效率增益 | 5 | 材料索引 + 脚本自动校验，减少人工逐条返工 | A5、E1 |
| R07 增益可验证性 | 5 | 同输入/同模型/同预算对照可复跑；run-log 记录条件 | E2 |
| R08 新增能力 | 5 | 三向证据映射 + 跨版本稳定 ID + 归并去向 | C1 |
| R09 方法改进 | 5 | 先落盘 partial、增量改进、失败可解释 | A2、F1 |
| R10 创新证据 | 5 | changes.json 前后值与归并依据可作为创新证据 | C2 |
| R11 调用与易用性 | 3 | 统一 `scripts/main.py` 子命令，相对路径调用 | A5 |
| R12 运行稳定性 | 4 | 空目录/坏 JSON/坏编码不崩溃，重复运行结果一致 | F1–F2 |
| R13 异常处理 | 3 | 缺材料/缺全文/冲突显式标注，不静默删除 | F3 |
| R14 文档完整性 | 3 | SKILL.md + conventions.md + checklist.md 齐备 | G1 |
| R15 资源可复用性 | 4 | 纯标准库、schema 可复用、脚本无外部依赖 | G2 |
| R16 分享推广价值 | 3 | 适用范围声明 + 领域可替换说明 + 使用说明 | G3 |

## 6. 自检清单（逐条可勾选）

- [ ] A1 result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log `[脚本 check]`
- [ ] A2 先落盘 partial 骨架，之后只增量改进；change_log 从骨架到成稿留痕 `[脚本 init]`
- [ ] A3 terms/pending/sources/evidence/changes/run-log/summary 七份产物齐备，缺项显式标注
- [ ] A4 `sources` 每条 term_id/evidence_id/source_id 均可在对应文件中回溯 `[脚本 evidence]`
- [ ] A5 脚本用相对路径 `scripts/main.py` 调用，退出码 0；selftest 通过
- [ ] B1 每条术语的 zh/en/定义/边界/别名都有 evidence_ids，无裸定义
- [ ] B2 每条 evidence 有 locator + 逐字 quote，quote 为材料原文字串；无凭领域常识补写
- [ ] B3 中英对应、子方向、使用边界与原文用法一致；冲突标 `[冲突待确认]`
- [ ] C1 无悬空 evidence_id/source_id/term_id `[脚本 evidence]`；未使用证据已清理或注明
- [ ] C2 changes.json 每项含 before/after，归并写 merge_into；旧 ID 跨版本保留 `[脚本 check]`
- [ ] D1 待补证表每项有 reason；来源 reading_status ∈ {read,unread,missing,access_failed,concept_mismatch} `[脚本 check]`
- [ ] D2 summary.md 写明范围、收录/待补证数量、修订与缺口
- [ ] E1 术语 ID 唯一稳定 `[脚本 check]`；run-log 记录执行条件与实际工具
- [ ] E2 run-log 含原始输出与修改记录，可供同条件复跑
- [ ] F1 空目录/坏 JSON/缺输入三种情况均写合法 result.json、不抛异常 `[脚本 selftest]`
- [ ] F2 同一输入两次运行结果一致（稳定 ID 由内容哈希生成）
- [ ] F3 未确认/冲突/缺软件/缺数据如实写入 uncertainty/pending_human，不编造、不静默删除
- [ ] G1 SKILL.md、conventions.md、checklist.md 存在且内容一致
- [ ] G2 脚本仅用 Python 标准库，无外部依赖
- [ ] G3 适用范围与领域替换规则在 SKILL.md 声明，分享方可直接复用

完整处置动作见 `references/checklist.md`；schema 见 `references/conventions.md`。

## 7. 降级策略

- 缺 PDF 解析/OCR：用可用工具（pdftotext/渲染/OCR）；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 材料冲突（同一术语两个来源不一致）：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 候选词证据不足：进入 `pending.json` 并写 reason，不靠关键词出现次数补定义、不硬填数量。
- 材料超长 / 格式不认识：按可用部分产出 `partial`，在 `limitations` 说明未处理部分及原因。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 |
| `scripts/main.py evidence` | Step 3 术语↔证据↔来源溯源校验（locator+quote） |
| `scripts/main.py check` | Step 3 术语 ID / 待补证 / changes / 来源状态三查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，按规则提升状态 |
| `scripts/main.py selfcheck` | 最小夹具全流程自检，退出码 0 为通过 |
| `scripts/selftest.py` | 空目录/坏 JSON/全流程三种场景自检 |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
