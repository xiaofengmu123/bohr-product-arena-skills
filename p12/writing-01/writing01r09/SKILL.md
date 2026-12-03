---
name: academic-writing-facttrace
description: >
  在给定科研材料（事实底稿、实验记录、图表、参考文献）上完成学术论文的生成、改写、校对、
  格式、引用、双语或结构化写作，产出可继续编辑的章节稿。触发条件：/input/case.json 的任务
  属于学术写作且要求交付可编辑学术产物。核心保证：每个数值/单位/样本量/图注/关键结论以
  [S:claim_id] 回溯到材料 locator + 逐字 quote；每条 [C:key] 真正支撑所在句并在文末定义；
  缺项显式标注；先落盘 partial 骨架、再增量改进、终复核。相对基础 Agent 的增益是"证据映射 +
  逐字校验 + 一致性收口"，而非更长的文本。
version: 3.0.0
---

# 学术写作：事实可追溯引擎（fact-traceable academic writing）

## 1. 角色与何时使用

把通用模型约束为"只在给定材料内取事实、逐条标注来源与引用"的学术写作引擎。

- **使用**：`/input/case.json` 属于学术写作（生成/改写/校对/格式/引用/双语/结构化），目标是可编辑章节稿。
- **不使用**：纯检索、无材料凭空写作、与写作无关的问答或一次性脚本。
- **增益点**：材料索引 → 证据映射（locator + 逐字 quote）→ 逐字校验 → 一致性收口 → 改动留痕。四字目标：**写得实、引得对、全得起来、改得动**。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务说明、`output_contract`、材料清单）与 `/input/task.md`（题目与运行约定）。
- 材料按题面在 `/input/` 或 `/input/materials/`；PDF 用 `pdftotext` 真实解析，图片/表格用 OCR/渲染，**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终可编辑产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录用相对路径 `scripts/main.py` 调用，路径以命令行传入。

## 3. 输出契约

必产出 `/app/output/result.json`：顶层含 `case_id` + **`output_contract` 的全部字段**（原样保留键名，缺值给 `null`/`[]`）+ 固定附加字段：

| 字段 | 含义 |
|-|-|
| `case_id` | `/input/case.json` 的 `id`/`case_id`，缺省用文件名 |
| `status` | `complete\|partial\|insufficient_evidence\|input_error\|failed`，与实际完成度一致 |
| `sources` | 每条事实/引用的来源（材料 locator + 文献条目） |
| `uncertainty` / `pending_human` | 冲突、缺口、无法确认、需人工项 |
| `change_log` | 每次改动的 ts/step/note |

主稿件为可编辑 Markdown，写 `/app/output/manuscript.md`（保留章节层级、图注编号、引用格式）。要求 docx/xlsx/pptx 时另渲染真实 PDF/PNG 预览。每个事实断言标 `[S:claim_id]`，每条引用标 `[C:key]`，文末用 `[C:key]` 定义文献条目。完整 schema 见 `references/conventions.md`。

## 4. 执行流程（总预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不编造数据。**

- **Step 0 骨架（0–3 分钟）**：读 `case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `material_index.json`、`contract_meta.json`、`result.json`（status=partial，deliverable 未产出）。
- **Step 1 索引与抽取（3–15 分钟）**：逐材料读取，抽取数值/单位/样本量/图注/结论/文献，写回
  `material_index.json` 的 `claims`（每条含 locator + **逐字 quote**）与 `citations`，记录 `conflicts`/`gaps`。
- **Step 2 撰写（15–30 分钟）**：按 `output_contract` 与学科模板写 `manuscript.md`；每个数字/引用挂 `[S:]`/`[C:]`；缺项标 `[缺失]`/`[待确认]`，不硬填。
- **Step 3 复核（30–40 分钟）**：执行
  `python3 scripts/main.py evidence --draft /app/output/manuscript.md --index /app/work/material_index.json --work /app/work`
  再执行
  `python3 scripts/main.py check --draft /app/output/manuscript.md --index /app/work/material_index.json --result /app/output/result.json --work /app/work`
  修正悬空标记、缺 locator/quote、逐字不匹配、引用未定义、图表编号缺口。
- **Step 4 收口（40–50 分钟）**：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  回填 `sources`/`uncertainty`，状态提升为 `complete` 当且仅当无悬空、无缺 trace、无逐字不匹配且 deliverable 已产出；补 `pending_human`，渲染预览，留 5–10 分钟余量。交付前跑 `python3 scripts/main.py selfcheck`。

## 5. 证据溯源规则（逐字校验）

- 每个关键结论/数值/单位/样本量/图注写 `[S:claim_id]`；claim 在 `material_index.json` 含 `locator`（如 `materials/exp1.pdf#p3`）与 `quote`（材料原文字串，取不到标 `[无法解析]`）。
- `evidence` 命令**实际读取材料文本**，校验 quote 是逐字子串（空白归一化后），不是只查索引自洽。
- 每条 `[C:key]` 在文末参考文献区定义，作者/年份/期刊/卷期/DOI 来自给定文献；缺失写 `unknown`，禁止杜撰 DOI；不得装饰性引用或错配。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 稿件是完整可编辑章节稿，不是提纲、写作建议或素材堆叠
- [ ] 每个数值/单位/样本量/图注/作者/年份/期刊/DOI 可在 material_index 或文献条目回溯
- [ ] 每条 claim 有 locator + 逐字 quote，且 quote 与材料文本逐字一致（`evidence` 通过）
- [ ] 每条 `[C:key]` 在文末定义且真正支撑所在句；无悬空、无装饰性引用
- [ ] 摘要与结果、正文与图注、方法与步骤无未说明冲突；图/表编号连续；声明字段齐备或标 `[缺失]`
- [ ] 缺项/冲突/无法确认已写入 uncertainty/pending_human 与 limitations，无编造
- [ ] change_log 从骨架到成稿逐次留痕；`main.py selfcheck` 退出码 0

## 7. 降级策略（缺什么标什么，绝不编造）

| 情况 | 处置 |
|-|-|
| PDF/OCR 解析失败 | 标 `[无法解析]`，不凭文件名补内容；`evidence` 记 `quote_unverifiable` |
| 图表缺图注 | 图注标 `[缺失]`，正文描述标 `[待确认]`，计入 uncertainty |
| 文献取不到全文 | 仅用给定元数据引用，缺字段写 `unknown`，不补 DOI |
| 材料数值/口径冲突 | 并列各方+来源，标 `[冲突待确认]`；取舍显式声明依据 |
| 材料超长 | 按可用部分产出 partial，说明未处理部分 |
| 坏 JSON/坏编码/空输入 | 不崩溃，写合法结果（`input_error`/`insufficient_evidence`），记录到 errors |
| 脚本失败 | 保留已落盘骨架，手工补字段，失败原因写入 errors |

## 8. 脚本调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料文本抽取 |
| `scripts/main.py evidence` | 逐字校验 `[S:]`/`[C:]` 与材料文本 |
| `scripts/main.py check` | 章节/图表/引用/结果一致性检查 |
| `scripts/main.py merge` | 合并报告回填 result.json，自动定状态 |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |

实现细节见 `scripts/core_impl.py`；schema 与标记语法见 `references/conventions.md`。
