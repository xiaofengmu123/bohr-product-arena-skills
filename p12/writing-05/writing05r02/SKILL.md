---
name: discussion-drafting
description: >
  从研究记录与来源状态明确的讨论提纲起草科研论文讨论正文，预防冗余防御性表达。核心保证：
  研究事实、待核实问题、未来建议三层分离；真实限制必须有材料定位（locator + 逐字 quote）；
  防御性表达六类候选可扫描、可处置；正文交付为清洁可编辑稿（不附来源表/自评表），溯源与
  运行记录留档于 result.json 与 claim_map。适用于“讨论起草/改写/防防御性表达”类任务。
version: 3.0.0
---

# 讨论起草与防御性表达预防（discussion-drafting）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“边界清楚的讨论起草引擎”：只在给定研究记录与提纲内取事实，把每一句
归入研究事实 / 待核实问题 / 未来建议 / 真实限制 / 防御性表达五类，产出主张有据、可直接继续
编辑的讨论正文。

- **何时使用**：`/input/case.json` 的任务是从科研材料起草或改写论文讨论正文，且要求防止把
  提纲里的待核实问题写成研究缺陷、防止无材料支持的退让弱化有依据的发现时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与讨论起草无关的通用任务。
- **相对基础 Agent 的增益**：三层分类（事实/待核实/未来）、防御性表达候选扫描、主张强度
  标定（观察到/表明/初步表明/推测）、正文与溯源分离（正文清洁、溯源留档）、早落盘增量改进。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与文体/字数要求）与
  `/input/task.md`（题目与评分/运行约定）。
- 材料按题面提供，可能在 `/input/` 或 `/input/materials/` 子目录；PDF/图片需真实解析
  （`pdftotext`/渲染/OCR），**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终可编辑正文与 `result.json` 写 `/app/output/`。
- 本 Skill 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段（详见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `case_id`/`caseId`/`id`，缺省用文件名主干；
- output_contract 字段：以 case.json 的 `output_contract` 为准原样回显；未定义时默认
  `deliverable`、`fact_source_map`、`version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每条事实/限定的来源 `[{claim_id, kind, locator, quote, strength, disposition}]`；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工决断项；
- `change_log`：每次改动的 ts/step/status/note。

主稿件 `/app/output/discussion.md` 是**完整、可编辑的讨论正文**，保留 Markdown 层级与字数/
文体要求；**正文内不出现 `[S:]`/`[C:]` 溯源标记、不附来源表/自评表**，溯源与运行记录由执行器
留档在 `result.json` 与 `/app/work/claim_map.json`（claim_map 每条 fact/limitation 含
locator + 逐字 quote）。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘一版合法 result.json 骨架（status=partial）与 claim_map /
materials_index / budget，此后只做增量改进，绝不因重跑丢失已落盘内容；任何阶段不得编造数据。**

| 阶段 | 时间预算 | 请求 | 输入 → 输出 | checkpoint gate（结束前必须落盘） |
|-|-|-|-|-|
| Step 0 骨架 | 0–120 s | ≤8 | case.json/task.md → result.json(partial) + claim_map 骨架 + materials_index + budget | 合法 result.json 已写 |
| Step 1 证据抽取 | 120–420 s | ≤20 | 材料 → claim_map 填实（fact/limitation 含 locator+逐字 quote） | claim_map 可回溯 |
| Step 2 三层分类+防御扫描 | 420–600 s | ≤15 | 提纲+claim_map → 三层分类 + scan_report | 待核实/未来/防御候选已标 |
| Step 3 起草正文 | 600–780 s | ≤15 | claim_map → discussion.md 首版（清洁、字数范围内） | 首版成稿落盘 |
| Step 4 复核收口 | 780–900 s | ≤6 | 正文 → check + merge + selfcheck 通过 | status 提升、契约回填 |

- **Step 0**：执行 `python3 scripts/main.py init --input /input --output /app/output --work /app/work`。
  空输入自动降级 `insufficient_evidence`，坏 JSON 降级 `input_error`。
- **Step 1**：逐材料读取，抽取关键结论、数值、单位、样本量、图注，写入 `claim_map.json` 的
  `claims`（每条 fact/limitation 含 locator + 逐字 quote，quote 是材料原文字串，取不到标
  `gaps`），记录 `conflicts`。
- **Step 2**：把提纲逐项归类 `observed / unverified / future / limitation`，执行
  `python3 scripts/main.py scan --input /input --work /app/work` 产出防御性表达候选；
  `unverified`/`future` 不得以研究缺陷口吻进入正文。
- **Step 3**：按文体与字数范围写 `discussion.md`：发现写清楚、限定有依据、段落先说观点；防御性
  候选逐条处置（删除 / 改写为正向范围 / 保留真实边界）；缺项记 uncertainty，不在正文堆占位符。
- **Step 4**：执行
  `python3 scripts/main.py check --draft /app/output/discussion.md --index /app/work/claim_map.json --result /app/output/result.json --work /app/work`，
  按报告修正清洁正文、字数、契约、溯源与待核实泄漏问题；再执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  回填 sources/uncertainty/契约字段并提升 status；最终
  `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算；核心原则“先落盘、再增量、终复核”。每阶段到期未达标则先落盘当前 partial
再继续，不空转。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] discussion.md 是完整可编辑讨论正文，无 `[S:]`/`[C:]` 标记、无来源表/自评表（R4/S 复现记录）
- [ ] 研究事实、待核实问题、未来建议三层分离；提纲“待核实”未写成研究缺陷（R1/R2）
- [ ] 真实限制有 locator+逐字 quote；未报告信息未写成具体缺陷；阴性结果与设计边界保留（R2/R3）
- [ ] 主张强度动词与证据匹配（观察到/表明/初步表明/推测）；有依据判断不加“可能/仅供参考”（R3）
- [ ] 六类防御性候选经 scan 后逐条处置，必要限定未误删；段落先说观点（R1）
- [ ] 文体、字数范围达标；每步改动留痕于 change_log（R4/S 任务流程）

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF/图片解析：用可用工具（pdftotext/渲染/OCR）；失败标 `[无法解析]`，不凭文件名补内容。
- 提纲“待核实/未来”无证据：标 `unverified`/`future` 并写入 uncertainty，不写成缺陷。
- 材料冲突：并列各方+来源，标 `conflict`；需取舍时显式声明依据。
- 字数/文体无法满足、材料超长、格式不认识：按可用部分产出 partial，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（前 3 分钟 hard gate） |
| `scripts/main.py scan` | Step 2 防御性表达候选 + 提纲来源状态扫描 |
| `scripts/main.py check` | Step 4 清洁正文/字数/契约/溯源/待核实泄漏三查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，回填 sources/uncertainty/契约字段并提升 status |
| `scripts/selftest.py` | 最小夹具自检（含空输入/坏 JSON 降级），退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema、三层分类、防御性表达目录）、
`references/checklist.md`（清单与降级矩阵）。
