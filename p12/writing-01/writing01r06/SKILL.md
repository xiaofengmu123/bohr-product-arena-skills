---
name: academic-paper-writing
description: >
  在给定科研材料（事实底稿、实验记录、图表、参考文献）上完成学术论文的生成、改写、校对、
  格式、引用、双语或结构化写作。核心保证：先建三份可复核中间表示（plan.json / figure_model.json /
  material_index.json），再派生正文；每个数值、单位、样本量、图注、结论以 [S:claim_id] 溯源到
  locator + 逐字 quote，每条 [C:key] 引用可回溯且真正支撑所在句；缺项显式标注、冲突并列保留、
  改动留痕。产出可继续编辑的稿件与可复核的 result.json。
  适用于学术写作类任务：写得实、引得对、全得起来、改得动。
version: 3.0.0
---

# 学术论文写作（中间表示与可复核）

## 1. 角色与何时使用

本 Skill 把通用模型约束为「先建中间表示、再派生正文、后自动复核」的事实可追溯写作引擎。

- **何时使用**：`/input/case.json` 的任务属于学术写作的生成/改写/校对/格式/引用/双语/结构化
  写作，且目标为可编辑学术产物时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与学术写作无关的通用任务。
- **相对基础 Agent 的增益**：plan.json（章节计划与术语表）、figure_model.json（图表模型）、
  material_index.json（locator+逐字 quote）三份中间表示，实现材料↔图表↔正文三向对齐；论断↔引用
  绑定；章节/图注缺项检测；冲突并列与待核清单；自动证据校验回路。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与约束）与 `/input/task.md`。
- 科研材料在 `/input/` 或 `/input/materials/` 子目录；PDF 用 `pdftotext`/渲染/OCR 真实解析，
  图表用渲染/OCR，**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）用相对路径
  `scripts/main.py` 调用，路径参数命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`：顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段（完整 schema 见 `references/conventions.md`）：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准，未知键不删不改名，缺失值
  null/[]；未定义时默认 `deliverable`、`fact_source_map`、`version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources` / `uncertainty` / `pending_human` / `change_log` / `errors` / `degradations`。

主稿件写 `/app/output/manuscript.md`（保留层级、图注编号、引用格式）；要求 docx/xlsx/pptx 时
另渲染真实 PDF/PNG 预览。每个事实断言用 `[S:claim_id]` 标来源、`[C:key]` 标引用，文末用
`[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI` 定义文献条目。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟先落盘 result.json 骨架与三份中间表示，之后只做增量改进；任何阶段不编造数据。**

- **Step 0 骨架落盘**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/contract_meta.json`、`plan.json`、`figure_model.json`、`material_index.json`
  与 `/app/output/result.json`（status=partial，deliverable 未产出）。空输入自动降级
  `insufficient_evidence`，坏 JSON 降级 `input_error`。

- **Step 1 建中间表示**（3–15 分钟，约 10–20 次请求）
  逐材料抽取关键断言/数值/单位/样本量/图注/文献，写回 `material_index.json` 的 `claims`
  （**每条含 locator + 逐字 quote**）与 `citations`；登记 `conflicts`/`gaps`。按 output_contract
  与学科模板把必写章节写入 `plan.json`（含术语表 glossary）；把每张图/表的图注、面板、
  key_values 写入 `figure_model.json` 并指回 claim_id。quote 取不到标 `[无法解析]`。

- **Step 2 派生正文**（15–30 分钟，约 15–25 次请求）
  从三份中间表示写 `/app/output/manuscript.md`：每个事实/数字/图注/引用挂 `[S:]`/`[C:]`；
  缺项标 `[缺失]`/`[待确认]`，不硬填；每节写完后把该节用到的 claim_id 回填 plan.json。

- **Step 3 自动复核**（30–40 分钟，约 8–12 次请求）
  执行
  `python3 scripts/main.py evidence --draft /app/output/manuscript.md --index /app/work/material_index.json --work /app/work`
  再执行
  `python3 scripts/main.py check --draft /app/output/manuscript.md --plan /app/work/plan.json --index /app/work/material_index.json --figure-model /app/work/figure_model.json --result /app/output/result.json --work /app/work`
  按报告修正悬空来源/引用、缺 locator/quote、缺章节、图表编号冲突、未定义引用、未覆盖待核标记。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  汇总 `deliverable`/`fact_source_map`/`version_limits`，执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并 evidence/check 报告（自动回填 sources/uncertainty，status 提升为 complete 当且仅当
  无悬空、无缺 trace、无缺口且 deliverable 已产出）；手工补 pending_human，渲染预览；留 5–10
  分钟余量。最终 `python3 scripts/selftest.py`（或 `python3 scripts/main.py selfcheck`）通过后交付。

（时间/请求数为预算示意；核心原则是「先落盘、再增量、终复核」。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 稿件是完整可编辑章节稿，不是提纲、写作建议或素材堆叠
- [ ] 每个数值/单位/样本量/图注/作者/年份/期刊/DOI 可在 material_index 或文献条目回溯
- [ ] 每个 claim 有 locator + 逐字 quote；图表关键值在 figure_model 登记并指回 claim_id
- [ ] 每条 `[C:key]` 文末定义且支撑所在句，无装饰性、无错配、无悬空
- [ ] 关键章节、图表、参考文献、声明字段齐备，缺项显式标注，编号连续
- [ ] 摘要与结果、正文与图注、方法与步骤无冲突；待核清单已输出
- [ ] 改动留痕（change_log 记录每次修改）
- [ ] 未确认/冲突/缺软件/缺数据如实写入 uncertainty/pending_human 与 limitations，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；schema 见 `references/conventions.md`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败标 `[无法解析]`，不凭文件名或标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 null，不杜撰 DOI。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 缺图注/材料超长/格式不认识：按可用部分产出 partial，status=partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（insufficient_evidence/input_error）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote） |
| `scripts/main.py check` | Step 3 章节/图表/引用/待核一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告，自动回填 sources/uncertainty |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）、
`references/section_templates.md`（章节模板与学科规范）。

## 8. 最小调用示例（示意，非正式案例）

```bash
# 0) 骨架落盘（前 3 分钟）
python3 scripts/main.py init --input /input --output /app/output --work /app/work
# 1) 建中间表示（Agent 填写 plan/figure_model/material_index）
# 2) 派生正文 → /app/output/manuscript.md
# 3) 复核
python3 scripts/main.py evidence --draft /app/output/manuscript.md \
  --index /app/work/material_index.json --work /app/work
python3 scripts/main.py check --draft /app/output/manuscript.md \
  --plan /app/work/plan.json --index /app/work/material_index.json \
  --figure-model /app/work/figure_model.json \
  --result /app/output/result.json --work /app/work
# 4) 收口
python3 scripts/main.py merge --result /app/output/result.json --work /app/work
python3 scripts/selftest.py
```

示意 result.json（仅结构，非正式案例结果）：

```json
{"case_id": "example", "status": "partial", "deliverable": null,
 "sources": [], "uncertainty": [], "pending_human": [], "change_log": []}
```
