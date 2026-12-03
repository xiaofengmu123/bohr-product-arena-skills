---
name: discussion-drafting-anti-defensive
description: >
  在给定研究记录、来源状态明确的讨论提纲与文体/字数要求下，起草主张有据、边界清楚、
  可直接继续编辑的科研论文讨论（Discussion）正文。核心机制：把每条材料论断按证据状态
  分级（有据发现/推断/待核实问题/未来建议/设计边界/阴性结果/真实限制/冲突/缺失），
  待核实问题不写成研究缺陷，有据发现不被无依据退让冲淡；自动检测冗余防御性表达并
  按"必要限定五条件"保留真实科学边界。触发词：讨论、Discussion、讨论段起草、防御性
  表达、冗余设防、主张校准、边界保护。适用于学术讨论部分的起草、改写与回读校对。
version: 1.0.0
---

# 讨论起草：防冗余防御性表达（discussion drafting, anti-defensive）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"分得清、限得准、改得动"的讨论起草引擎：只从给定材料取事实，
逐条标注证据状态，产出可编辑、可逐条复核的讨论正文。

- **何时使用**：当 `/input/case.json` 的任务要求根据研究记录＋讨论提纲起草/改写 Discussion 正文，
  或对已有讨论做"防御性表达清理/主张校准"时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与讨论起草无关的通用任务。
- **相对基础 Agent 的增益**：证据状态分级（claim status）、防御性表达函数级扫描、必要限定五条件、
  材料索引（locator + 逐字 quote）、前 3 分钟落盘骨架、确定性脚本与可复核 result.json。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、案例材料与逐案说明）与 `/input/task.md`
  （题面与运行约定）。材料可能在 `/input/`、`/input/materials/` 子目录，或内嵌在 case.json 文本字段中。
- 材料发现不假设固定文件名/键名；PDF 需真实解析（`pdftotext`/渲染/OCR），图片表格用 OCR/渲染，
  **不依据文件名或领域标签补造数据**；单文件 >2MB 跳过并记录。
- 中间产物写 `/app/work/`；最终正文与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部字段 + 固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 为准（dict/list/list-of-dict 均支持，缺值 `null`/`[]`，
  不改名不删未知键）；未定义时默认 `deliverable`、`fact_source_map`、`version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources` / `uncertainty` / `pending_human` / `change_log` / `errors` / `degradations` / `runtime`。

主产物为完整可编辑讨论正文（默认 `/app/output/discussion.md`，文件名以 output_contract 为准）。
**正文不含来源表、自评表与 `[S:]`/`[C:]` 内部标记**；来源核对与运行记录由执行器写入
`material_index.json` 与 result.json。完整 schema 见 `references/rules.md`。

## 4. 核心机制：证据状态分级 + 防御性表达处置

**先分级，再起草。** 把材料中每条论断归入唯一状态（见 `references/rules.md` 第 1 节）：

- 只有 `finding`/`negative_result`/`design_boundary`/`real_limitation`（带 locator+逐字 quote）
  可作为已发生的事实进正文；
- `inference` 按证据强度措辞（"提示/表明"），不得写成唯一机制；
- `unverified_question` 与 `future_recommendation` **不得写成研究缺陷或结论否定**，写成待核实项或未来工作；
- `conflict`/`missing` 显式标注 `[冲突待确认]`/`[缺失]`。

**防御性表达按函数判断，不按禁词硬删。** 六类线索（道歉式/歉意开场/叠层对冲/未声称之否认/
反射式对比/自我评级）由 `scripts/main.py check` 扫描为候选，逐条判断：删空框架、改写有用内容、
保留必要限定。**必要限定五条件**：影响论断有效性、证据解释、应用范围、研究设计或读者正确使用时，
限定必须保留并写清、写一次、放对位置。优先"正向范围"：把对象/条件/比较范围直接写进主张，
不靠免责声明收窄。

## 5. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得编造数据。**

- **Step 0 读取与骨架（0–3 分钟，4–8 次请求）**
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，deliverable 未产出）。空输入自动 `insufficient_evidence`，坏 JSON 自动 `input_error`。

- **Step 1 材料索引与证据分级（3–15 分钟，10–20 次请求）**
  逐材料读取，抽取关键论断写回 `material_index.json` 的 `claims`（每条含 `status` +
  `locator` + **逐字 quote**）与 `citations`；记录 `conflicts`/`gaps`；把文体、字数范围、
  字数单位写回 `contract_meta.json`（`style`/`word_unit`/`word_min`/`word_max`）。

- **Step 2 起草（15–30 分钟，15–25 次请求）**
  按证据状态分级与文体/范围写 `/app/work/discussion.draft.md`：发现写清楚、边界用正向范围、
  阴性结果如实、待核实问题不写缺陷；每个事实断言挂 `[S:claim_id]`，可选引用挂 `[C:key]`；
  缺项标 `[缺失]`/`[待确认]`，不硬填。

- **Step 3 一致性复核（30–40 分钟，8–12 次请求）**
  执行 `python3 scripts/main.py evidence --draft /app/work/discussion.draft.md --index /app/work/material_index.json --work /app/work`，
  再执行 `python3 scripts/main.py check --draft ... --index ... --result /app/output/result.json --work /app/work`；
  按报告修正悬空来源/引用、缺 locator/quote、防御性候选、字数/文体不符、未决标记。

- **Step 4 收口（40–50 分钟，5–8 次请求）**
  执行 `python3 scripts/main.py finalize --draft /app/work/discussion.draft.md --index /app/work/material_index.json --result /app/output/result.json --deliver /app/output/discussion.md --work /app/work`
  去除内部标记生成干净正文、合并 evidence/check 报告与材料索引回 result.json（自动回填
  sources/uncertainty/version_limits），status 由 partial 提升为 complete 当且仅当无悬空、无缺 trace、
  无未决标记且 deliverable 已产出；再手工补 `pending_human`，留 5–10 分钟余量，执行
  `python3 -B scripts/selftest.py` 通过后交付。

## 6. 自检清单（逐条对应评分维度）

见 `references/checklist.md`，核心项：

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 待核实问题未写成缺陷；每处限定命中必要五条件之一；无道歉/叠层对冲/未声称之否认等空防御句
- [ ] 每个数值/单位/样本量可回溯到 locator + 逐字 quote；推断与事实强度区分；无悬空 `[S:]`/`[C:]`
- [ ] 正文是完整可编辑讨论段（按文体与字数范围），非提纲/建议/素材堆叠
- [ ] 正文无来源表/自评表/内部标记；缺项已显式标注并写入 uncertainty/pending_human
- [ ] 改动留痕（change_log 记录每次修改）；冲突/缺数据如实入 uncertainty 与 limitations，无编造
- [ ] `python3 -B scripts/main.py selfcheck` 与 `python3 -B scripts/selftest.py` 退出码 0

## 7. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败标 `[无法解析]`，不凭文件名/标签补写。
- 文献取不到全文：仅用给定元数据引用，缺字段 `unknown`，不杜撰 DOI/卷期。
- 材料冲突：并列各方＋来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 文体/字数未指定：留空 `contract_meta` 并写入 `pending_human`，按最保守风格起草并标注。
- 材料超长/格式不认识：按可用部分产出 `partial`，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + material_index + contract_meta） |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+逐字 quote，悬空检测） |
| `scripts/main.py check` | Step 3 防御性表达扫描 + 字数/文体范围 + 溯源一致性 |
| `scripts/main.py finalize` | Step 4 去除内部标记、合并报告、提升 status |
| `scripts/main.py merge` | 仅合并 evidence/check 报告回 result.json |
| `scripts/main.py selfcheck` / `scripts/selftest.py` | 最小夹具自检，退出码 0 通过 |

细则见 `references/rules.md`（状态分级/防御性处置/schema）、`references/checklist.md`（清单与降级）。
