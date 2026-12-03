---
name: fact-ledger-writing
description: >
  在给定科研材料（事实底稿、实验记录、图表、参考文献）上完成学术论文的生成、改写、
  校对、格式、引用、双语与结构化写作。本 Skill 采用「事实台账（fact ledger）先行」架构：
  先把每条数值/单位/样本量/图注/关键结论抽取为台账条目（locator + 逐字 quote + 引用键），
  再按成稿计划（draft plan）组装正文，最后执行确定性审计。保证每个 [S:id] 可回溯、
  每条 [C:key] 真支撑所在句、缺项显式标注，产出可编辑稿件与可复核 result.json。
version: 3.0.0
---

# 学术论文写作（fact-ledger writing）

## 1. 角色与何时使用

本 Skill 把通用模型约束为「事实台账先行的学术写作引擎」：先在材料上抽取事实台账，
再由台账组装成稿，最后静态审计。适用：`/input/case.json` 的任务属于学术论文的生成、
改写、校对、格式、引用、双语或结构化写作，目标是产出可编辑产物时触发。
不适用：纯文献检索、无材料凭空写作、仅问答、与学术写作无关的通用任务。
相对基础 Agent 的增益：台账先行（先登记事实再写句）、材料-图表-正文三向对齐、
论断-引用绑定、章节缺项检测、数值一致性与悬空引用自动审计、改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与约束）与
  `/input/task.md`（题目与评分/运行约定）。
- 科研材料按题面提供，位于 `/input/` 或 `/input/materials/`；PDF 用
  pdftotext/渲染/OCR 真实解析，图片表格用 OCR/渲染，**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract **全部字段** +
固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认
  `deliverable`、`fact_source_map`、`version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`；
- `sources` / `fact_source_map`：每条事实/引用的来源（locator + 逐字 quote + 文献条目）；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `change_log` / `errors` / `degradations` / `runtime`：改动留痕、错误与降级记录。

主稿件作为可编辑 Markdown 写 `/app/output/manuscript.md`（保留层级、图注编号、引用格式）；
要求 docx/xlsx/pptx 时另渲染真实 PDF/PNG 预览。每个事实性断言用 `[S:id]` 标来源、
`[C:key]` 标引用，文末用 `[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI` 定义条目。
完整 schema 与 status 语义见 `references/conventions.md`。

## 4. 核心方法：台账先行（与“先写后补”不同）

执行顺序刻意反向：**先建台账，再写正文**，使每条事实在进入成稿前就有来源。

1. `material_index` 材料索引：发现全部材料文件并记录解析状态；
2. `fact_ledger` 事实台账：逐条登记 id/类型/断言/locator/逐字 quote/引用键；
3. `bibliography` 文献台账：登记作者/年份/题名/期刊/卷期/DOI；
4. `draft_plan` 成稿计划：章节（含 required）、声明字段、图表编号、各节承载事实；
5. `manuscript.md` 由计划组装；`audit` 校验台账→稿件→章节，报告合并回 result.json。

## 5. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与三份中间表示，之后只做增量改进；
任何阶段不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读取 `/input/case.json`、`task.md`，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/materials.json`、`ledger.json`、`bibliography.json`、`plan.json` 与
  `/app/output/result.json`（status=partial）。空输入自动降级为 `insufficient_evidence`。

- **Step 1 台账抽取**（3–15 分钟，约 10–20 次请求）
  逐材料读取，把数值、单位、样本量、图注、关键结论、文献条目登记进 `ledger.json` /
  `bibliography.json`（**每条含 locator + 逐字 quote**）；缺口写 `gaps`、冲突写
  `conflicts`。quote 必须是材料原文字串，取不到标 `[无法解析]`。

- **Step 2 计划与组装**（15–30 分钟，约 15–25 次请求）
  按题目模板写 `plan.json`（章节/声明/图表/事实分配），执行
  `python3 scripts/main.py scaffold --plan /app/work/plan.json --ledger /app/work/ledger.json
  --output /app/output/manuscript.md` 生成结构完整骨架；在骨架内填充正文，
  每个事实/引用挂 `[S:]`/`[C:]`，缺项标 `[缺失]`/`[待确认]`。

- **Step 3 审计复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py audit --draft /app/output/manuscript.md
  --ledger /app/work/ledger.json --biblio /app/work/bibliography.json
  --plan /app/work/plan.json --result /app/output/result.json --work /app/work`
  按报告修正悬空来源/引用、缺 locator/quote、缺章节、图表编号冲突、数值不一致。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  补 `pending_human`，渲染预览，留 5–10 分钟余量；重复 Step 3 直到无 error 且
  gaps/conflicts 全部 `resolved`。最终执行 `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算示意；核心原则「先落盘、再增量、终审计」。）

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log（A 节，实际效果）
- [ ] 稿件是完整可编辑章节稿，不是提纲、写作建议或素材堆叠（B/D 节，实际效果）
- [ ] 每个数值/单位/样本量/图注/作者/年份/期刊/DOI 可在 ledger 或文献条目回溯（B/C 节，实际效果/创新增益）
- [ ] 每条 claim 有 locator + 逐字 quote；每条 `[C:key]` 在文末定义且支撑所在句（C 节，创新增益）
- [ ] 关键章节、图表、参考文献、声明字段齐备，缺项已显式标注（D 节，实际效果）
- [ ] 摘要与结果、正文与图注、方法与步骤无冲突；待核清单已输出（B 节，使用增益）
- [ ] 改动留痕，change_log 记录每次修改（A 节，可核验性）
- [ ] 未确认/冲突/缺软件/缺数据已如实写入 uncertainty/pending_human 与 limitations（F 节，可靠体验）

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用
`python3 scripts/main.py audit` 与 `python3 scripts/main.py selfcheck`。

## 7. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 材料冲突：并列各方 + 来源，写入 `ledger.conflicts` 并标 `[冲突待确认]`；取舍时显式声明依据。
- 缺图注 / 材料超长（>2 MB）/ 格式不认识：按可用部分产出 partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`/`degradations`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + 三份中间表示） |
| `scripts/main.py scaffold` | Step 2 由 draft-plan 生成结构完整的稿件骨架 |
| `scripts/main.py audit` | Step 3 台账→文献→稿件→章节四层审计并合并到 result.json |
| `scripts/main.py selfcheck` | 最小夹具全流程自检，退出码 0 为通过 |

schema 见 `references/conventions.md`，清单与降级见 `references/checklist.md`。
