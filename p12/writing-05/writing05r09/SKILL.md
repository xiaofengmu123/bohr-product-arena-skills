---
name: discussion-drafting
description: >
  在给定研究记录、来源状态明确的讨论提纲与文体/字数要求下，起草可继续编辑的科研讨论正文。
  核心保证：把研究事实、待核实问题与未来建议分开陈述；只保留有据可查的设计边界、阴性结果与
  真实限制；不把提纲里的"会不会还有别的因素"写成研究已存在的缺陷，不添加无材料依据的退让。
  每个数值/结论/限定以 [S:claim_id] 溯源到材料索引的 locator + 逐字 quote（仅标注稿），
  交付稿去除全部标注，不含来源表或自评表。适用于"科研写作—讨论起草/改写/限定校准"类任务。
version: 1.0.0
---

# 讨论起草：防冗余防御性表达（discussion-drafting）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"讨论起草引擎"：只从给定材料取事实，逐条区分认识论状态，
主张强度与证据等级匹配，产出可直接继续编辑的完整讨论正文。

- **何时使用**：`/input/case.json` 任务属于科研讨论的起草/改写/限定校准时触发；
  材料含研究记录 + 来源状态明确的提纲 + 文体与字数范围。
- **不使用**：纯文献检索、无材料凭空写作、与讨论起草无关的通用任务。
- **相对基础 Agent 的增益**：主张三分类（事实/待核实/未来）、防御性表达审计、
  证据映射（locator + 逐字 quote）、"先落盘、再增量、终复核"的执行纪律。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与约束）与
  `/input/task.md`（题目与运行约定）。材料可能在 `/input/` 或 `/input/materials/`。
- PDF 需真实解析（`pdftotext`/渲染/OCR），图片表格用 OCR/渲染，**不按文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终交付稿与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下以相对路径
  `scripts/main.py` 调用，路径参数由命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** + 固定附加字段：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认
  `deliverable`、`fact_source_map`、`version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources` / `fact_source_map`：每条 claim 的来源（claim_id + locator + 逐字 quote + epistemic + used）；
- `uncertainty` / `pending_human`：悬空标注、未解决 hedge、冲突、缺口、需人工确认项；
- `change_log`：每次改动的 ts/step/note。

完整 schema 见 `references/checklist.md`。交付稿写 `/app/output/discussion.md`，是
**干净的可编辑正文**：不含 `[S:]`/`[C:]` 标注、不含来源表/自评表/待核实清单。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟必须先落盘 partial 骨架与材料索引，之后只做增量改进；任何阶段不得编造数据。**

- **Step 0 骨架（0–3 分钟，4–8 次请求）**：读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，deliverable 未产出）。空输入/坏 JSON 自动降级为 `insufficient_evidence`/`input_error`。

- **Step 1 材料索引与三分类（3–15 分钟，10–20 次请求）**：逐材料读取，抽取关键断言/数值/单位/样本量/
  图注/文献，写回 `material_index.json` 的 `claims`（每条含 `epistemic`、`locator`、**逐字 quote**）、
  `citations`、`conflicts`、`gaps`，并填 `requirements`（文体/字数/语言/范围）。quote 必须是原文，
  取不到标 `[无法解析]`。提纲中的待核实问题归入 `unverified_question`，不得归为 `limitation`。

- **Step 2 起草（15–30 分钟，15–25 次请求）**：按提纲写 `/app/work/draft_annotated.md`，
  每个事实/数值/限定挂 `[S:claim_id]`、文献挂 `[C:key]`；待核实问题写成未来建议或显式未知，
  不写成已存在缺陷；只保留有据的边界/阴性结果/真实限制；缺项标 `[待确认]`，不硬填。执行
  `python3 scripts/main.py strip --draft /app/work/draft_annotated.md --output /app/output/discussion.md`
  生成干净交付稿。

- **Step 3 复核（30–40 分钟，8–12 次请求）**：依次执行
  `python3 scripts/main.py evidence --draft /app/work/draft_annotated.md --index /app/work/material_index.json --work /app/work`、
  `python3 scripts/main.py audit --draft /app/work/draft_annotated.md --index /app/work/material_index.json --work /app/work`、
  `python3 scripts/main.py check --draft /app/work/draft_annotated.md --deliverable /app/output/discussion.md --index /app/work/material_index.json --result /app/output/result.json --work /app/work`。
  按报告修正悬空标注、缺 locator/quote、未解决的防御性 hedge、字数/文体、交付稿残留标注。

- **Step 4 收口（40–50 分钟，5–8 次请求）**：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并报告并回填 sources/uncertainty/pending_human/version_limits/change_log（无悬空、无缺口、
  无未解决 hedge 且交付稿合规才升 complete）；再手工补 pending_human；留 5–10 分钟余量。
  最终执行 `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck` 通过后交付。

（时间为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 主张三分类齐备：事实/待核实/未来，未把待核实问题写成缺陷
- [ ] 每个数值/单位/样本量/图注可在 material_index 回溯（locator + 逐字 quote）
- [ ] 每条 `[C:key]` 有定义且支撑所在句，无装饰性、无错配；无悬空 `[S:]`/`[C:]`
- [ ] 设计边界、阴性结果、真实限制保留；强度动词与证据等级匹配
- [ ] 交付稿是完整可编辑正文、字数/文体达标、无标注/来源表/自评表
- [ ] 摘要与结论、正文与图注、方法与步骤无未说明冲突；待核清单已输出
- [ ] 改动留痕（change_log 记录每次修改）
- [ ] 未确认/冲突/缺数据已如实写入 uncertainty/pending_human 与 limitations，无编造

完整清单（含逐项处置动作与 schema）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF/OCR：用可用工具；失败标 `[无法解析]`，不凭文件名或标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 材料超长/格式不认识/缺图注：按可用部分产出 partial，status=partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote） |
| `scripts/main.py audit` | Step 3 防御性表达审计（hedge 溯源） |
| `scripts/main.py strip` | Step 2 去标注生成干净交付稿 |
| `scripts/main.py check` | Step 3 交付稿/字数/状态三查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/checklist.md`（清单、降级、schema、主张分类与防御模式）。
