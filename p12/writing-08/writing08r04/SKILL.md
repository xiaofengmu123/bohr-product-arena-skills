---
name: bilingual-termbase
description: >
  在给定科研材料上建设中英专业术语库：搜集候选术语、核对原文用法与中英概念对应、归并重复
  表达、给出简要含义与使用边界，并把无法确认项放入待补证表。适用于术语积累（建表）、旧表
  核校、按变更请求维护三类任务。核心保证：每个术语的中文/英文/定义/使用边界都通过
  locator + 逐字 quote 绑定到来源；缺证据、冲突、访问失败时显式标注，绝不编造、不凑数。
version: 1.0.0
---

# 中英术语库建设（evidence-traced bilingual terminology）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"证据可追溯的中英术语库建设引擎"：只在给定材料内取事实，逐条术语
标注来源与证据，产出可复核、可维护的术语库与待补证表。

- **何时使用**：当 `/input/case.json` 的任务属于术语积累（建表）、旧表核校（审已有表）、
  按变更请求维护，且目标产物是术语表、待补证表、证据、来源、变更与运行记录时触发。
- **不使用**：纯翻译、无材料凭空编词、仅问答、与术语库无关的通用任务。
- **相对基础 Agent 的增益**：术语—证据—来源三向绑定（locator + 逐字 quote）、中英对应逐项
  核验、重复词形归并留痕、缺项/冲突显式入待补证表、C01/C02/C03 三案例共用同一契约与脚本。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料清单与约束）与
  `/input/task.md`（题目与评分/运行约定）。
- 材料可能位于 `/input/` 或 `materials/`、`source-cards/`、`cases/C0X/` 等子目录；由
  `scripts/main.py init` 递归发现并写入 `material_index.json`（记录路径、大小、SHA-256、
  业务类型、读取状态）。PDF 需真实解析（pdftotext/渲染/OCR），图片表格用 OCR/渲染，
  **不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + `deliverables`（output_contract
全部字段的产物描述）+ 固定附加字段（完整 schema 见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用输入目录名；
- `deliverables`：以 `output_contract` 为准；未定义时默认 7 个业务产物 `terms`、`pending`、
  `sources`、`evidence`、`changes`、`run_log`、`summary`，各自记录 file/required/produced/count；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources` / `uncertainty` / `pending_human` / `change_log` / `errors` / `degradations` / `runtime`。

业务产物（均落 `/app/output/`）：
- `terms.json`：稳定 ID、中英文、子方向、简要定义、使用边界、别名、证据 ID、收录状态、评审状态；
- `pending.json`：无法确认条目 + 原因 + 关联；
- `sources.json`：文献标识、真实原文短引文、具体位置、实际阅读范围、条目关联；
- `evidence.json`：locator + 逐字 quote + 支持角色（定义/用法/对应/边界）；
- `changes.json`：合并/修订/新增/弃用的前后值与依据；
- `run-log.json`：执行条件、实际工具、步骤、未完成部分；
- `summary.md`：可读总结（完成范围、limitations、待办）。

每个术语的 `evidence_ids` 必须解析到 `evidence.json`；每条证据必须有 `source_id`（解析到
`sources.json`）、`locator` 与**逐字 quote**。取不到原文时不得补写，须进 `pending.json` 并
写入 `uncertainty`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与 material_index，之后只做增量改进；任何
阶段不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）：读 `/input/case.json`、`task.md`，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，产出
  `material_index.json`、`contract_meta.json`、`/app/output/result.json`（status=partial）。
  空输入自动降级 `insufficient_evidence`，坏 JSON 降级 `input_error`。

- **Step 1 材料阅读与候选抽取**（3–15 分钟，约 10–20 次请求）：逐材料读取，抽取候选术语、
  原文用法、中英对应、定义与边界，写回 `material_index.json` 的 drafts 与 `sources.json`、
  `evidence.json` 草稿（每条证据含 locator + 逐字 quote）；记录 `conflicts` 与 `gaps`。

- **Step 2 核对与建表**（15–30 分钟，约 15–25 次请求）：核对概念对应、归并重复词形（写
  `changes.json` 记录前后值与依据）、确定收录/待补证状态，落盘 `terms.json`、`pending.json`、
  `sources.json`、`evidence.json`、`changes.json`、`run-log.json`、`summary.md`。

- **Step 3 一致性复核**（30–40 分钟，约 8–12 次请求）：执行
  `python3 scripts/main.py evidence --work /app/work` 与
  `python3 scripts/main.py check --work /app/work`，按报告修正悬空 ID、缺 locator/quote、
  缺字段、证据错配。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work` 回填
  sources/uncertainty/change_log 并按规则提升 status；手工补 `pending_human`；留余量跑
  `python3 scripts/selftest.py`，退出码 0 后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + deliverables（output_contract 全字段）+ status/sources/uncertainty/pending_human/change_log
- [ ] terms.json 每条含稳定 ID、中英文、子方向、定义、使用边界、别名、证据 ID、收录状态
- [ ] 每个术语的 evidence_ids 可解析；每条证据有 source_id + locator + 逐字 quote，无占位符漏报
- [ ] 每条术语的中文/英文/定义/边界都可回溯到材料，无凭领域常识补写；补写处已标并进待补证
- [ ] 重复词形归并/修订/弃用在 changes.json 留痕（含 before/after 与依据）
- [ ] 无法确认项全部进 pending.json 并注明原因；来源缺失/未读/访问失败状态如实标注
- [ ] run-log.json 记录执行条件、实际工具、步骤、未完成部分；summary.md 写明 limitations
- [ ] 无悬空 source_id/evidence_id/term_id；缺项显式标注，status 与实际完成度一致
- [ ] change_log 记录每次改动（ts/step/note）；未确认/冲突/缺数据如实入 uncertainty，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略（缺什么标什么，绝不编造）

- 缺 PDF 解析/OCR：用可用工具；失败把该来源标 `access_failed`，不凭文件名或标签补内容。
- 文献取不到全文：仅用给定元数据引用，`read_scope` 写真实范围，DOI 缺失写 `unknown`，不杜撰。
- 中英对应不确定/冲突：进 `pending.json`，注明 `insufficient_evidence` 或 `concept_mismatch`。
- 来源卡与 sources.json 是同一材料的阅读版与结构化版，不重复计数；`unread`/`missing`/`access_failed`/`concept_mismatch` 严格区分。
- 材料超长/格式不认识：按可用部分产出 partial，未处理部分写入 `runtime.unfinished` 与 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote+三向关联） |
| `scripts/main.py check` | Step 3 产物齐备/关联一致/缺项显式化三查 |
| `scripts/main.py merge` | Step 4 合并报告、回填 sources/uncertainty、提升 status |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

完整 schema 见 `references/conventions.md`；清单与降级细则见 `references/checklist.md`。
