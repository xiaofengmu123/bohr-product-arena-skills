---
name: bilingual-terminology-library
description: >
  面向已冻结科研领域/子方向，从给定材料中搜集、核验、归并并维护中英术语库：检查原文
  用法与中英概念对应，归并重复表达，为每条术语给出简要定义、使用边界、别名、来源位置
  与收录状态；无法确认的条目进待补证表并说明原因。核心保证：terms→evidence→sources
  三层双向可回溯，每条关键结论挂 locator + 逐字 quote，缺项显式标注；result.json 的
  字段与 output_contract 逐一对齐并内嵌全部产物，附 change_log。适用于 C01 旧表评审、
  C02 新表建表、C03 旧表维护三类术语库任务。
version: 2.0.0
---

# 中英术语库建设（traceable bilingual terminology library）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"事实可追溯的术语库整理引擎"：只在给定材料内取事实，逐条标注
来源与引用，产出可编辑、可逐条复核的中英术语表。

- **何时使用**：当 `/input/case.json` 属于中英术语库的建表/评审/维护任务（输入含目标领域、
  概念范围、数量目标、来源材料；维护任务另附旧表与变更请求）时触发。
- **已冻结领域**：本包默认聚焦"多孔材料的气体吸附与孔结构表征"，直接对应 C01–C03 三个
  公开案例的材料套件。换领域须在运行前公开并冻结，保留 C01–C03 的业务结构；不做范围外的
  通用问答。
- **不使用**：纯文献检索、无材料凭空建表、与术语库无关的通用任务。
- **相对基础 Agent 的增益**：材料索引、证据映射（locator + 逐字 quote）、术语-证据-来源
  三层对齐、中英概念绑定、缺项检测、维护留痕、契约字段逐一对齐 result.json。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与约束）与
  `/input/task.md`（题目与评分/运行约定）；如存在 `/input/materials/` 或题目指定的
  子目录，一并扫描，不假设固定文件名。
- 本地路径相对于相应 `case.json`。来源卡与 `sources.json` 是同一份材料的阅读版与结构化版，
  不能重复计数。来源状态四值：未提供 `missing`、已有未读 `unread`、访问失败 `access_failed`、
  已读 `read`。
- PDF 用 `pdftotext`/渲染/OCR 真实解析，图片表格用 OCR/渲染；**不依据文件名或领域标签补造
  数据**。单文件超过 2MB 跳过并记录。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段。缺省契约（case.json 未给时）为七个产物：

- `terms.json`：稳定 ID、中英文、子方向、简要定义、使用边界、别名、证据 ID、收录状态；
- `pending.json`：无法确认的条目 + 原因 + 补证路径（可为空，但必须存在）；
- `sources.json`：文献标识、真实原文短引文、具体位置、实际阅读范围、条目关联；
- `evidence.json`：证据映射（evidence_id → source_id → term_ids → quote → locator）；
- `changes.json`：合并去向与修改前后值；
- `run-log.json`：公开输入、原始输出、执行条件、实际工具、未完成部分；
- `summary.md`：适用范围、建表结果、待补证、修改记录、局限、核验状态。

**result.json 字段逐一对齐 output_contract**：每个契约字段以同名顶层键**内嵌完整内容**，
并附 `<field>__meta`（file/path/present/sha256/read_error）；固定字段为 `status`、
`uncertainty`、`pending_human`、`change_log`。`status ∈ complete|partial|
insufficient_evidence|input_error|failed`，与实际完成度一致。完整 schema 见
`references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段
不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读取 `/input/case.json`、`task.md`，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial）。空输入自动降级 `insufficient_evidence`，坏 JSON 降级 `input_error`。

- **Step 1 材料索引与候选抽取**（3–15 分钟，约 10–20 次请求）
  逐材料读取，抽取候选术语、原文用法、中英对应，写回 `material_index.json` 的 `claims`
  （每条含 locator + 逐字 quote）与 `citations`；记录 `conflicts/gaps`。quote 必须是材料
  原文字串，取不到标 `[无法解析]`。

- **Step 2 建表/评审/维护**（15–30 分钟，约 15–25 次请求）
  按 output_contract 写 `/app/output/` 下七个产物：术语挂 `evidence_ids`，证据挂
  `source_id + term_ids + quote + locator`，缺项进 `pending.json`，维护变更写 `changes.json`
  （保留原始版本与稳定 ID，不静默删除）。数量目标不得靠编造凑齐。

- **Step 3 证据与一致性复核**（30–40 分钟，约 8–12 次请求）
  依次执行 `python3 scripts/main.py evidence ...` 与 `python3 scripts/main.py check ...`，
  按报告修正悬空 source_id/evidence_id、缺 locator/quote、缺项、孤儿证据、合并去向缺失。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --output /app/output
  --work /app/work`，把七个产物内嵌回 result.json，自动回填 status/sources/uncertainty/
  pending_human/change_log（无悬空、无缺 trace、产物齐全时 status 才升 complete）；手工补
  `pending_human` 与 limitations，留 5–10 分钟余量。最终 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/uncertainty/pending_human/change_log
- [ ] 七个产物齐全且是完整可编辑数据，不是提纲/建议/素材堆叠
- [ ] 每个 zh/en/定义/使用边界/别名可经 evidence_ids → source_id 回溯到材料 locator + 逐字 quote
- [ ] 每条 evidence 有 locator + 逐字 quote；`match/partial` 证据的来源 status=read
- [ ] 无悬空 evidence_id/source_id/term_id；无孤儿证据；无悬空 read 来源
- [ ] 待补证条目均含 reason + detail + next_action，不因数量目标编造
- [ ] changes 记录合并去向与修改前后值；稳定 ID 不因增删改变
- [ ] summary 覆盖适用范围/建表结果/待补证/修改记录/局限/核验状态
- [ ] change_log 从骨架到成稿每次改动留痕（ts/step/note）
- [ ] 未确认/冲突/缺软件/缺数据如实写入 uncertainty/pending_human 与 limitations

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `null`/`unknown`，不杜撰 DOI。
- 概念不对应：evidence 记 `concept_mismatch`，术语进 pending，不强行配对。
- 材料冲突：并列各方 + 来源，标 `conflicting`；需取舍时显式声明依据。
- 来源缺失/访问失败：记 `missing/access_failed`，进 pending，不伪装已读。
- 材料超长/格式不认识：按可用部分产出 partial，status=partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `uncertainty`/`change_log`。
- 输入为空/坏 JSON/坏编码：写合法结果（`insufficient_evidence`/`input_error`），不崩溃。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + 材料索引 + 契约元数据） |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator + quote + 三层交叉引用） |
| `scripts/main.py check` | Step 3 schema/关联/摘要/产物存在性/result.json 契约检查 |
| `scripts/main.py merge` | Step 4 合并产物到 result.json，回填状态与 change_log |
| `scripts/selftest.py` | 最小夹具自检（正常/空输入/坏JSON/缺输入），退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
