---
name: discussion-drafting
description: >
  在给定研究记录与讨论提纲上起草科研论文「讨论」正文：把研究事实、待核实问题与未来建议
  分开，去除无证据支撑的冗余防御性表达，保留有依据的设计边界、阴性结果与真实限制，按指定
  文体与字数交付完整可编辑正文。每个关键结论以 locator + 逐字 quote 溯源到材料，证据映射
  evidence_map 按 category / claim_type / evidence_strength / source_status / hedge 细分，
  正文不附加来源表或自评表。适用于科研讨论起草、改写与边界核校任务。
version: 2.0.0
---

# 科研讨论起草（defensive-hedge-aware discussion drafting）

## 1. 角色与何时使用

本 Skill 把通用模型约束为「讨论起草引擎」：只在给定材料内取事实，先做三分类（研究事实 /
待核实问题 / 未来建议），再落笔成文，并逐条审计防御性表达与证据溯源。

- **何时使用**：`/input/case.json` 的任务是「从研究记录 + 讨论提纲起草讨论正文」，目标是
  交付可继续编辑的讨论稿时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与讨论起草无关的通用任务。
- **相对基础 Agent 的增益**：三分类防串位、防御性表达审计（有依据限定 vs 无依据退让）、
  细粒度 evidence_map、边界/阴性结果保留检查、缺项显式标注、先落盘后增量。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务说明、`output_contract`、材料与逐案要求）与
  `/input/task.md`（题目与运行约定）。case 文件可能名为 `input.json`/`task.json`，需容错。
- 材料可能在 `/input/materials/` 子目录或内联于 case.json；PDF 用 `pdftotext`/渲染/OCR
  真实解析，图片表格用 OCR/渲染，**不依据文件名或领域标签补造数据**。
- 文本按 `utf-8-sig` 读取并容错（BOM/坏编码/坏 JSON 降级，不崩溃）；单文件 >2MB 跳过记录。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下以相对路径
  `scripts/main.py` 调用，路径以命令行参数传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层 = `case_id` + **output_contract 全部字段** + 固定
附加字段（详见 `references/conventions.md`）：

- `case_id`：来自 `case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准，未知键不删不改名，缺失给
  `null`/`[]`；未定义时默认 `deliverable / fact_source_map / evidence_map / version_limits /
  word_range`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与完成度一致；
- `deliverable`：主产物相对路径（默认 `discussion.md`）；
- `evidence_map`：细粒度证据映射（数组，每条含 `claim_id / category / claim_type /
  claim_text / source_locator / source_quote / source_status / evidence_strength / hedge`）；
- `sources` / `fact_source_map`：扁平溯源视图；`uncertainty` / `pending_human`：待确认项；
- `change_log`：每次改动 ts/step/note；`errors` / `degradations` / `runtime`。

主产物为完整可编辑 Markdown 讨论正文，默认写 `/app/output/discussion.md`。**正文不附来源表
或自评表**：溯源与核对全部进 `result.json` 与 `/app/work/`，正文保持干净可续编。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段
不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/contract_meta.json`、`material_index.json`、`/app/output/result.json`
  （status=partial，deliverable 未产出）。空输入自动降级 `insufficient_evidence`。

- **Step 1 材料索引与证据抽取**（3–15 分钟，约 10–20 次请求）
  逐材料抽取关键断言、数值、单位、样本量、显著性、图注、提纲条目，写回
  `material_index.json` 的 `claims`（每条含 locator + **逐字 quote**）与 `citations`；
  记录 `conflicts` 与 `gaps`。quote 必须是材料原文字串，取不到标 `[无法解析]`。

- **Step 2 三分类与证据映射**（15–25 分钟，约 10–15 次请求）
  把每条主张归入 finding / question / suggestion / limitation / boundary / negative_result，
  生成 `/app/work/evidence_map.json`（结构见 `references/conventions.md` §4）；区分
  `reported_finding` 与 `unverified_question`，把提纲「待核实」项显式转 question/suggestion，
  不写成既成缺陷。

- **Step 3 起草正文**（25–40 分钟，约 15–25 次请求）
  按 `spec`（文体、范围、字数）写 `/app/output/discussion.md`；发现用肯定/定量表述并写明
  适用条件；保留设计边界、阴性结果、真实限制；删除或改写无依据削弱词；缺项标
  `[缺失]`/`[待确认]`，不硬填；正文不挂来源标记、不附来源表。

- **Step 4 复核与收口**（40–50 分钟，约 8–12 次请求）
  依次执行：
  `python3 scripts/main.py audit --draft /app/output/discussion.md --evidence
  /app/work/evidence_map.json --index /app/work/material_index.json --work /app/work`
  `python3 scripts/main.py check --draft /app/output/discussion.md --evidence
  /app/work/evidence_map.json --index /app/work/material_index.json --result
  /app/output/result.json --work /app/work`
  按报告修正 unsupported/unmapped hedge、orphan claim、无源数字、lost boundary、字数问题；
  再执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并报告，回填 sources/fact_source_map/evidence_map/uncertainty，状态仅在无悬空、无无源
  数字、无待核 hedge、deliverable 已产出且字数合规时升 `complete`。最后
  `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck` 通过后交付，留余量。

（时间/请求数为预算示意；核心原则「先落盘、再增量、终复核」。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 正文是完整可编辑讨论稿，不是提纲、写作建议或素材堆叠；不附来源表/自评表
- [ ] 每条主张已三分类；提纲「待核实」项未写成既成缺陷
- [ ] 每个数值/单位/样本量/显著性/图注/结论可回溯到 locator + 逐字 quote
- [ ] 每条 claim 在 evidence_map 有 claim_type / evidence_strength / source_status / hedge
- [ ] 无依据削弱词已去除或改写；有依据限定（边界/阴性/真实限制）保留且挂证据
- [ ] 摘要（若要求）与结果、正文与图注、方法与步骤无冲突；字数在范围内
- [ ] 改动留痕（change_log 记录每次修改）；未确认/冲突/缺数据写入 uncertainty/pending_human
完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名/标签补写。
- 文献取不到全文：仅用给定元数据引用，缺失字段写 `unknown`，不杜撰 DOI。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 缺图注 / 材料超长 / 格式不认识：按可用部分产出 `partial`，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空 / 坏 JSON / 坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（partial result.json + 材料索引） |
| `scripts/main.py audit` | Step 4 防御性表达审计 + 证据溯源校验（locator+quote） |
| `scripts/main.py check` | Step 4 字数/类别/边界/契约一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，自动回填并收口状态 |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema 与三分类规则）、`references/checklist.md`（清单与降级）。
