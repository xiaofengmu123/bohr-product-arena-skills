---
name: defensive-language-revision
description: >
  对照研究记录与编辑要求，清除科研讨论稿中的冗余防御性表达（无据疑虑、先设立再否认的
  强主张、反复削弱已有发现的空泛退让），同时逐字保住必要限定（非随机设计、阴性结果、研究
  明确报告的限制）与授权范围。核心保证：边界先行（先把"必须保留"抽成保护清单再允许编辑）、
  span 锚定可重放的改动计划、每条改动以 basis_kind 声明 reported/not_reported 依据、
  每个关键结论以 locator + 逐字 quote 溯源，产出完整修订稿、主要改动说明与可复核的
  result.json，缺项显式标注、不编造。适用于"去除稿件中的冗余防御性表达"类任务：
  删得准、留得住、改得可复现。
version: 3.0.0
---

# 去冗余防御性表达（defensive-language revision）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"证据驱动的防御性表达清理引擎"：**只在给定材料内判定一句话是
'多余退让'还是'必要限定'**，先建保护清单、再落最小改动、后做三查收口，产出可逐条复核的修订稿。

- **何时使用**：`/input/case.json` 的任务属于"去除稿件中的冗余防御性表达/删去多余退让、
  留下必要限定"时触发；输入为研究记录 + 完整原稿（讨论正文）+ 编辑要求。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与改稿无关的通用任务。
- **相对基础 Agent 的增益**：边界先行的保护清单、span 锚定可重放改动、`basis_kind`
  证据类型、completeness/boundary/fact 三查、逐字 quote 溯源与改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料清单）与 `/input/task.md`
  （题目与运行约定）；材料在 `/input/materials/` 或题面指定位置。
- 材料含研究记录、完整原稿（讨论正文）与编辑要求；PDF 需真实解析（`pdftotext`/渲染/OCR），
  图片表格用 OCR/渲染工具，**不依据文件名或领域标签补造内容**。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入；不联网。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段**（缺值
给 `null`/`[]`，未知键不删不改名）+ 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`/`caseId`，缺省用目录名；
- `result`：`{text, path, format}`，`text` 为**完整修订讨论正文**（干净可编辑 Markdown，
  不带内联溯源标记），满足 DW02 的 `result.text`；`path` 指向 `/app/output/manuscript_revised.md`；
- `evidence`：每条改动 `{edit_id, category, decision, before, after, basis_kind, basis, quote,
  reason, locator}`，是"主要改动说明及材料依据"的可复核形式；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际一致；
- `sources` / `uncertainties` / `pending_human` / `change_log` / `errors` / `degradations` /
  `runtime`。

**最终响应正文必须包含完整修订稿全文（DW01 主产物）**，与 `result.json` 的 `result.text`
同源；`result.json` 只多出证据与元数据。完整 schema 与判定规则见
`references/decision-rules.md`，清单与降级见 `references/checklist.md`。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得
编造数据、虚构 quote 或删除必要限定。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）：读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial）。空输入时自动降级为 `insufficient_evidence`。

- **Step 1 建索引与保护清单**（3–15 分钟，约 10–20 次请求）：逐材料读取，抽取数据、数值、
  阴性结果、限制与授权范围，写回 `material_index.json` 的 `claims`（每条含 locator + 逐字
  quote）。随后执行
  `python3 scripts/main.py scan --draft <原稿路径> --work /app/work`
  生成 `defense_candidates.json`（候选退让，只定位不删改），再执行
  `python3 scripts/main.py protect --draft <原稿路径> --index /app/work/material_index.json --work /app/work`
  生成 `protection_candidates.json`；据此手工确认并写 `protection_manifest.json`（必留清单）
  与 `edit_plan.json`（改动计划）。

- **Step 2 判定与计划**（15–30 分钟，约 15–25 次请求）：逐条复核候选，按
  `references/decision-rules.md` 的六类判定给每条 candidate 一个 decision（delete/modify/keep），
  写 `edit_plan.json`（每条含 before/occurrence/after + basis_kind + quote + reason）。

- **Step 3 应用与三查**（30–40 分钟，约 8–12 次请求）：执行
  `python3 scripts/main.py apply --plan /app/work/edit_plan.json --original <原稿路径> --output /app/output/manuscript_revised.md --work /app/work`
  （span 锚定、确定性重放，锚点悬空则整包拒绝、不半改），再执行
  `python3 scripts/main.py verify --original <原稿路径> --revised /app/output/manuscript_revised.md --plan /app/work/edit_plan.json --protection /app/work/protection_manifest.json --scan /app/work/defense_candidates.json --work /app/work`
  做 completeness/boundary/fact 三查；按报告修正悬空锚点、漏判候选、误删必要限定。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  把 scan/protect/apply/verify 报告合并回 result.json（自动回填 evidence/sources/uncertainties，
  status 仅在 result.text 非空、无硬违规、无未决警告时升 `complete`）；手工补 `pending_human`，
  留 5–10 分钟余量。最终执行 `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck`
  通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + result.text + evidence + status + uncertainties + sources + change_log
- [ ] manuscript_revised.md 是完整可编辑修订稿，不是提纲、写作建议或素材堆叠；最终响应正文=修订稿全文
- [ ] 每个数值/单位/样本量/阴性结果/限制可在 material_index 或 edit_plan 条目回溯（locator + 逐字 quote）
- [ ] 每条改动有 before/after/basis_kind/quote/reason；每条 necessary_qualification/out_of_scope 为 keep
- [ ] 非随机设计、阴性结果、明确限制、授权外文本全部在 protection_manifest 且 verify 后存活
- [ ] 每处候选防御性表达均有 decision（delete/modify/keep/no_change），无漏判；原稿合适处标 no_change 不为改而改
- [ ] 改动留痕（change_log 记录每次修改）；未确认/冲突/缺软件/缺数据如实写入 uncertainties 与 degradations

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 材料未报告某疑虑：该句按 `unfounded_doubt` 处理，**不替作者新增干扰因素**；依据写
  `basis_kind=not_reported`，禁止把"未报告"写成"不存在"。
- quote 取不到原文：该条目标 `[无法解析]`，计入 uncertainty，不杜撰。
- 材料间冲突：并列各方 + 来源，标 `[冲突待确认]`，计入 `pending_human`；需取舍时显式声明依据。
- 缺章节/材料超长/格式不认识：按可用部分产出 `partial`，status=partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 |
| `scripts/main.py scan` | Step 1 候选退让扫描（词表定位，不删改） |
| `scripts/main.py protect` | Step 1 保护清单候选（边界先行） |
| `scripts/main.py apply` | Step 3 span 锚定 + 确定性重放编辑 |
| `scripts/main.py verify` | Step 3 completeness/boundary/fact 三查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，自动回填并收口 status |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |
| `scripts/selftest.py` | 空输入/坏 JSON/正常/悬空/误删 五夹具自检 |

判定规则见 `references/decision-rules.md`（六类体系、basis_kind、保护清单），
清单与降级见 `references/checklist.md`。
