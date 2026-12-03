---
name: fact-traceable-academic-writing
description: >-
  在给定科研材料上完成学术论文的生成、改写、校对、格式与引用管理，并以“逐句可溯源”为核心保证：
  每条事实论断挂 [S:statement_id]，经 material_index 中的 claim_id 绑定材料 locator + 逐字 quote，
  每条 [C:key] 引用可回溯且真正支撑所在句；缺项显式标注，产出可编辑稿件与可复核 result.json。
  适用于学术写作类任务：写得实、引得对、全得起来、改得动。
version: 1.0.0
---

# 学术论文写作：证据溯源强化的可复核写作引擎

## 1. 角色与何时使用

本 Skill 把通用模型约束为“逐句可溯源的学术写作引擎”：只在给定科研材料内取事实，把每条事实论断
绑定到材料 locator 与逐字 quote，把每条引用绑定到真实文献条目，产出可编辑、可逐句复核的章节稿。

- **何时使用**：`/input/case.json` 的任务属于学术论文的生成、改写、校对、格式、引用、双语或结构化
  写作，且目标是产出可编辑学术产物时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与学术写作无关的通用任务。
- **相对基础 Agent 的增益**：材料索引、双向证据映射（statement↔claim）、逐字 quote 真伪核对、
  引用-论断绑定校验、章节/图表/声明缺项检测、一致性待核清单、改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料清单与约束）与 `/input/task.md`
  （题目与评分/运行约定）。
- 科研材料按题面提供，可能在 `/input/` 或 `/input/materials/` 等子目录；用 `scripts/main.py init`
  自动发现材料。PDF/Office/图片须真实解析（`pdftotext`/渲染/OCR/office 渲染），**不依据文件名或
  领域标签补造数据**；解析出的纯文本存 `/app/work/extracted/<material_id>.txt`，供 quote 核对。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径 `scripts/main.py`
  调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** + 固定附加字段
（完整 schema 见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准，未知键不删不改名，缺值给 `null`/`[]`；
  未定义时默认 `deliverable`、`fact_source_map`、`version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每条事实/引用的来源（claim 的 locator + quote + 核对状态，文献条目的作者/年份/期刊/DOI）；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 ts/step/note。

主稿件作为可编辑 Markdown 写 `/app/output/manuscript.md`（保留层级、图注编号、引用格式）；要求
docx/xlsx/pptx 时另渲染真实 PDF/PNG 预览。每个事实性断言用 `[S:statement_id]` 标来源、`[C:key]`
标引用，文末用 `[C:key]` 定义文献条目。缺失/冲突/无法确认处显式标 `[缺失]`/`[冲突待确认]`/
`[待确认]`/`[无法解析]`，禁止硬填。

## 4. 证据溯源协议（本包核心）

每条结论都必须能走通一条可机器校验的链：`[S:statement_id] → claim_id → locator + 逐字 quote`，
并支持反向回指（`claim.used_by` 含该 statement_id）。claim 按 `kind` 分类：`numeric / unit /
sample_size / statistic / figure_caption / table_caption / citation / term / method / conclusion`。
脚本 `evidence` 会：①查悬空 `[S:]`/`[C:]`；②查每句是否有 claim；③查 locator+quote 是否齐备；
④把 quote 归一化后与 `/app/work/extracted/` 的抽取文本做逐字子串核对，识别 `confirmed /
confirmed_fuzzy / not_found / unverified / too_short`。quote 必须取自材料原文字串，取不到标
`[无法解析]`，不得改写后冒充逐字 quote。完整字段定义见 `references/conventions.md`。

## 5. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得编造数据。**

- **Step 0 读取与骨架（0–3 分钟，约 4–8 次请求）**　读 `/input/case.json`、`task.md`，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，产出
  `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，deliverable 未产出）。空输入自动降级为 `insufficient_evidence`。
- **Step 1 材料解析与证据抽取（3–15 分钟，约 10–20 次请求）**　逐材料解析并抽取关键断言、数值、
  单位、样本量、图注、文献条目，写回 `material_index.json` 的 `materials/claims/statements/
  citations`（每条 claim 含 locator + 逐字 quote + kind + confidence + used_by），抽取文本落
  `extracted/`；记录 `conflicts` 与 `gaps`。
- **Step 2 撰写/改写稿件（15–30 分钟，约 15–25 次请求）**　按 output_contract 与学科模板写
  `/app/output/manuscript.md`；每个事实/数字/引用挂 `[S:]`/`[C:]`；缺项标 `[缺失]`/`[待确认]`。
- **Step 3 溯源与一致性复核（30–40 分钟，约 8–12 次请求）**　依次执行
  `python3 scripts/main.py evidence --draft /app/output/manuscript.md --index /app/work/material_index.json --work /app/work`
  与
  `python3 scripts/main.py check --draft /app/output/manuscript.md --index /app/work/material_index.json --result /app/output/result.json --work /app/work`；
  按报告修正悬空来源/引用、缺 locator/quote、quote 未命中、双向链接断裂、图表编号冲突。
- **Step 4 收口（40–50 分钟，约 5–8 次请求）**　执行
  `python3 scripts/main.py merge --result /app/output/result.json --index /app/work/material_index.json --work /app/work`
  把 evidence/check 报告合并回 result.json（自动回填 sources/uncertainty/pending_human），状态由
  partial 提升为 complete 当且仅当无悬空、无缺 trace、无 quote 未命中且 deliverable 已产出；再手工
  补 pending_human，渲染预览；留 5–10 分钟余量。最终 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 合法 JSON，含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 稿件是完整可编辑章节稿，不是提纲、写作建议或素材堆叠
- [ ] 每个数值/单位/样本量/显著性/图注挂 `[S:]`，每条 claim 有 locator + 逐字 quote 且核对通过
- [ ] 每条 `[C:key]` 在文末定义且 support 所在句，无装饰性引用、无错配；无悬空 `[S:]`/`[C:]`
- [ ] 关键章节、图表、参考文献、声明字段齐备，缺项已显式标注
- [ ] 摘要与结果、正文与图注、方法与步骤无冲突；待核清单已输出
- [ ] 改动留痕（change_log 记录每次修改）
- [ ] 未确认/冲突/缺软件/缺数据已如实写入 uncertainty/pending_human 与 limitations，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 缺 PDF 解析/OCR/office 渲染：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 缺图注 / 材料超长 / 格式不认识：按可用部分产出 partial，status=partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料发现 |
| `scripts/main.py evidence` | 溯源校验：`[S:]`/`[C:]` 双向映射 + locator + quote 真伪核对 |
| `scripts/main.py check` | 章节/图表/引用/状态标记/声明字段一致性检查 |
| `scripts/main.py merge` | 合并报告到 result.json，回填 sources/uncertainty 并诚实提升状态 |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |
| `scripts/selftest.py` | 独立自检：正常流程 + 空输入 + 坏 JSON 三种场景 |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。

## 9. 边界

不做“通用大而全”的写作系统；一个 Skill 只解决“给定材料上的可溯源学术写作”这一件事。没有真实
材料时输出“材料不足”，不用示例填充；示例产物必须显式标注为示例，不得冒充正式案例结果。
