---
name: bilingual-term-library
description: >
  在给定科研材料上建设、核验、维护中英专业术语库：为每个术语条目（中英文、子方向、
  简要定义、使用边界、别名、收录状态）建立 term→claim→evidence→source 四层证据链，
  每条结论都带 locator + 逐字 quote；重复词形合并留痕，无法确认项进入待补证表并说明
  原因。适用于科研写作的中英术语积累、旧表审计（C01）、从原始文献建表（C02）、
  按变更请求维护（C03）等任务，产出可逐条复核的术语表与 result.json。
version: 3.0.0
---

# 中英术语库建设（traceable bilingual terminology）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“事实可追溯的术语库引擎”：只在给定材料内取术语，逐条标注
来源与逐字引文，产出可编辑、可逐条复核的术语表。

- **何时使用**：当 `/input/case.json` 的任务属于“积累/审计/维护中英专业术语”，目标是
  产出可核验术语表时触发。三种固定业务结构：C01 旧表审计（含重复表达、缺学术来源的
  旧笔记）、C02 从原始文献语境建表、C03 按变更请求维护旧表。
- **不使用**：纯文献检索、无材料凭空写词条、仅问答、与术语库无关的通用任务。
- **相对基础 Agent 的增益**：材料索引、四层证据映射（locator + 逐字 quote）、
  术语结论级 claim 绑定、重复归并留痕、缺项检测、待补证表、改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与约束）与
  `/input/task.md`（题面与评分/运行约定）；**扫描输入目录，不假设固定文件名**。
- 材料可能在 `/input/`、`/input/materials/` 或 `source-cards/` 等子目录；JSON/MD/
  TXT 直接读取，PDF 需真实解析（`pdftotext`/渲染/OCR），图片表格用 OCR/渲染，
  **不依据文件名或领域标签补造数据**。来源卡与 `sources.json` 是同一材料的两种形态，
  不重复计数。
- 中间产物写 `/app/work/`；最终术语表与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段（schema 详见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认
  `terms`、`pending`、`sources`、`evidence`、`changes`、`run_log`、`summary`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 ts/step/note；
- `errors` / `degradations` / `runtime`：读取失败、降级、执行预算。

同时产出七个可编辑产物文件：

| 文件 | 最低内容 |
|-|-|
| `terms.json` | 稳定 ID、中英文、子方向、简要定义、使用边界、别名、证据 ID、收录状态 |
| `pending.json` | 待补证表（可为空），每条含 reason |
| `sources.json` | 文献标识、阅读范围、availability、DOI（缺失写 `unknown`） |
| `evidence.json` | 文献标识、真实原文短引文、具体 locator、条目关联 |
| `changes.json` | 修改前后值、合并去向、依据 |
| `run-log.json` | 公开输入、执行条件、实际工具、未完成部分 |
| `summary.md` | 使用说明与运行摘要 |

每个术语结论（zh/en/definition/usage_boundary/alias）都通过 `evidence_id` 挂到一条含
`locator + 逐字 quote` 的证据；无法确认项进 `pending.json` 并写原因。`collected` 表示
整理者收录，评审状态单独记 `review_status`。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；
任何阶段不得编造术语、引文、DOI。**

- **Step 0 读取与骨架（0–3 分钟，约 4–8 次请求）**
  读 `/input/case.json`、`task.md`，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `material_index.json`、`contract_meta.json` 与七个产物骨架及 `result.json`
  （status=partial）。空输入自动降级为 `insufficient_evidence`，坏 JSON 为 `input_error`。

- **Step 1 材料索引与候选收集（3–12 分钟，约 10–18 次请求）**
  逐材料读取，抽取候选术语与中英对应，写回 `terms.json`/`sources.json`/`evidence.json`；
  每条 evidence 含 `locator + 逐字 quote`，quote 取不到标 `[无法解析]`。记录
  `concept_match`（matched/mismatch/unverified）与 availability 四态。

- **Step 2 概念核验与建表（12–25 分钟，约 15–25 次请求）**
  核对原文用法与中英概念对应，归并重复词形（合并留痕），补简要定义、使用边界、别名，
  无法确认项写 `pending.json` 并说明 reason；缺项标 `[缺失]` 或 `[待确认]`，不硬填。

- **Step 3 一致性复核（25–35 分钟，约 8–12 次请求）**
  执行 `python3 scripts/main.py evidence --output /app/output --work /app/work` 与
  `python3 scripts/main.py check --output /app/output --work /app/work`，按报告修正
  悬空引用、缺 locator/quote、缺项、合并无去向、状态虚标。

- **Step 4 收口（35–45 分钟，约 5–8 次请求）**
  执行 `python3 scripts/main.py merge --output /app/output --work /app/work`，把
  evidence/check 报告合并回 result.json（自动回填 uncertainty/sources_summary，状态由
  partial 提升为 complete 当且仅当无悬空、无缺 trace、产物齐全、summary 非空）；再手工
  补 `pending_human`，完善 `summary.md`，留 5–10 分钟余量。最终
  `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/uncertainty/pending_human/change_log
- [ ] 术语表是完整可核验条目，不是术语清单或素材堆叠
- [ ] 每条结论（zh/en/定义/边界/别名）有 locator + 逐字 quote，quote 是材料原文
- [ ] 每条 evidence.source_id 在 sources 有定义；term/evidence 双向引用不悬空
- [ ] 重复词形合并有 before/after 与去向，同一论文不同入口归并到同一 source_id
- [ ] 摘要与术语表、正文与证据、变更前后无冲突；待核清单已输出
- [ ] 改动留痕（change_log 记录每次修改）
- [ ] 未确认/冲突/缺数据已如实写入 uncertainty/pending_human 与 limitations，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 来源取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 缺证据 / 材料超长 / 格式不认识：按可用部分产出 `partial`，status=partial，写 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote，四层证据链） |
| `scripts/main.py check` | Step 3 ID/引用/合并/状态一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，自动回填并提级 status |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）与 `references/checklist.md`（清单与降级）。
