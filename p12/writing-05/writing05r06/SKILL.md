---
name: discussion-drafting-guard
description: >
  在给定研究记录与来源状态明确的讨论提纲上，起草可直接编辑的科研讨论正文。核心保证：
  每个内容单元经结构化中间表示（plan.json → sentence_model.json）标注认识论层级
  （发现 / 边界 / 阴性结果 / 真实限制 / 待核实问题 / 未来建议 / 冗余设防），并以
  locator + 逐字 quote 溯源；正文干净无标注、无来源表、无自评表。专门预防"把待核实
  问题写成缺陷、把有据发现写成含糊"的冗余防御性表达。适用于科研写作中讨论章节的
  起草、改写、回读类任务。
version: 1.0.0
---

# 讨论起草守卫（evidence-bound discussion drafting）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"讨论起草引擎"：只从给定材料取事实，先把提纲与记录中的每个
内容单元归入**认识论层级**，再按层级对应的写法生成正文，产出可继续编辑的讨论初稿。

- **何时使用**：`/input/case.json` 的任务是科研讨论章节的起草/改写/回读，材料含研究记录
  与来源状态明确的提纲，且要求交付完整讨论正文时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、非讨论类学术写作。
- **相对基础 Agent 的增益**：认识论层级分类（发现/边界/阴性结果/真实限制/待核实/建议/
  冗余设防）、结构化中间表示、locator+逐字 quote 证据映射、防御性表达与事实强度检查。

**核心失败模式（本 Skill 专门对抗）**
1. 提纲里一句"待核实：会不会还有别的因素"被写成"本研究存在未控制混杂的缺陷"——把
   待核实问题升级为已存在的缺陷。
2. 没有资料支持的退让（"可能不具普遍性""难以排除……"）让有据的发现显得含糊。

## 2. 输入契约

- 运行时读取 `/input/case.json`（案例说明、output_contract、材料清单与约束）与
  `/input/task.md`（题目与评分/运行约定）；案例材料（研究记录、提纲）可能在
  `/input/` 或 `/input/materials/` 子目录，**必须扫描发现，不假设固定文件名**。
- 文本按 `utf-8-sig`/`utf-8`/`gb18030`/`utf-16` 顺序容错解码；坏 JSON/坏编码不崩溃，
  记入 `errors`/`degradations` 并继续。单文件 >2MB 跳过并记录。
- 中间产物写 `/app/work/`；最终正文与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段（schema 详见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准，未定义时默认 `deliverable`
  （指向正文文件路径）；未知键不删不改名，缺失值给 `null`/`[]`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `sources`：每条内容的来源（locator + 逐字 quote + 层级）；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 ts/step/note（复现记录由执行器留档）；
- `errors` / `degradations` / `runtime`：异常、降级、运行与哈希记录。

**正文产物**：完整讨论正文写 `/app/output/discussion.md`（保留要求的层级与文体，按指定字数
范围成稿）。正文**不带任何 `[S:]`/`[C:]` 标记、不附来源表、不附自评表**——溯源信息放在
`/app/work/sentence_model.json` 与 `result.json` 的 `sources`，正文保持可直接编辑的干净文本。

## 4. 核心方法：认识论层级 + 中间表示

每个内容单元先归入一个层级，再按层级规则写。层级与写法规则：

| 层级 | 含义 | 允许写法 | 禁止写法 |
|-|-|-|-|
| `finding` | 记录中实际观察/测得的结果 | 陈述式，写明条件："本研究观察到 X（在 Y 条件下）" | 无据弱化成"可能/或许" |
| `boundary` | 设计边界与适用范围 | 中性陈述纳入排除、样本、测量 | 把范围写成缺陷 |
| `negative_result` | 材料报告的阴性/无效结果 | 如实报告"未见显著差异" | 删除或改写成阳性 |
| `limitation_reported` | 材料明确标注且有依据的限制 | 具体、有据地陈述 | 泛化、加码 |
| `open_question` | 提纲标注待核实/材料未答 | "尚需进一步研究""本研究未测量 X" | 写成"本研究存在……缺陷" |
| `future_work` | 未来建议 | "未来可……"建议句式 | 写成缺陷 |
| `unsupported_caveat` | 无来源的退让/笼统设防 | **删除或改写**为有据层级 | 保留在正文 |
| `external` | 文献/背景知识（材料允许引用时） | 有据引用 | 无引用的断言 |

**两条硬规则**：open_question/future_work 不得写成缺陷；finding 不得被无据弱化词淹没。

**中间表示（本 Skill 的差异化核心）**，分两阶段落盘、逐句可复核：

- `/app/work/plan.json`：提纲点 → 层级 + 来源 + 改写指令（保留/改写/删除）+ 目标小节；
- `/app/work/sentence_model.json`：成稿逐句 → 文本 + 层级 + 证据强度（确定/限定成立/
  建议/待确认）+ 来源（locator+quote）+ 派生自哪个提纲点。

正文由 sentence_model 投影生成（只保留 `text`），保证"正文干净"与"逐句可溯"同时成立。

## 5. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟先落盘一版 result.json 骨架与材料索引，之后只做增量改进；任何阶段
不得编造数据。**

- **Step 0 读入与骨架（0–3 分钟，约 4–8 次请求）**：读 `/input/case.json`、`task.md`、
  扫描 `/input/` 全部材料；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `material_index.json`、`plan.json`、`sentence_model.json` 骨架与
  `result.json`（status=partial）。空输入自动降级为 `insufficient_evidence`。
- **Step 1 提纲分层（3–15 分钟，约 10–20 次请求）**：逐条读提纲与研究记录，为每个提纲点
  填 `plan.json` 的 tier/来源/改写指令；记录 `conflicts` 与 `gaps`，quote 必须是材料原文
  字串，取不到标 `[无法解析]`。
- **Step 2 起草正文（15–30 分钟，约 15–25 次请求）**：按 output_contract 与文体/字数要求
  写 `/app/output/discussion.md`，同时把每句回填到 `sentence_model.json`（text+tier+
  strength+来源）。缺项标 `[缺失]`/`[待确认]`，不硬填。
- **Step 3 逐句复核（30–40 分钟，约 8–12 次请求）**：执行
  `python3 scripts/main.py evidence --model /app/work/sentence_model.json --index /app/work/material_index.json --work /app/work`
  再执行
  `python3 scripts/main.py check --draft /app/output/discussion.md --model /app/work/sentence_model.json --index /app/work/material_index.json --result /app/output/result.json --work /app/work`
  按报告修正层级错配、冗余设防、悬空来源、字数越界。
- **Step 4 收口（40–50 分钟，约 5–8 次请求）**：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  合并 evidence/check 报告与 sources 回 result.json，状态提升为 complete 当且仅当无错误、
  无冗余设防、deliverable 已产出；留 5–10 分钟余量。最终
  `python3 scripts/selftest.py`（退出码 0）通过后交付。

## 6. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] discussion.md 是完整可编辑讨论正文，不是提纲、写作建议或素材堆叠；正文无任何溯源标记
- [ ] 每个数值/单位/样本量/显著性/结论都能在 material_index 或 sentence_model 回溯
- [ ] 每条 sentence 有 tier + locator + 逐字 quote；quote 来自材料原文字串
- [ ] open_question/future_work/boundary 句未写成缺陷（R1 防御性表达预防）
- [ ] finding 句无过度弱化词；阴性结果与设计边界如实保留（R2 科学边界）
- [ ] 摘要性结论与正文、正文与证据强度一致；无把待核实写成既有事实（R3 事实与证据力度）
- [ ] 文体、字数范围、层级结构齐备；缺项显式标注（R4 可用性与交付）
- [ ] change_log 从骨架到成稿留痕；哈希与运行记录可复现（S 复现记录）
- [ ] 未确认/冲突/缺软件/缺数据如实写入 uncertainty/pending_human 与 limitations，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 7. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名/标签补写。
- 材料间冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 缺图注/材料超长/格式不认识：按可用部分产出 partial，status=partial，写入 limitations。
- 文献取不到全文：仅用给定元数据，缺失字段写 `unknown`，不杜撰 DOI/年份。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（材料索引 + plan/sentence_model 骨架 + result.json） |
| `scripts/main.py evidence` | Step 3 层级/证据溯源校验（locator+quote） |
| `scripts/main.py check` | Step 3 防御性表达/事实强度/字数/契约检查 |
| `scripts/main.py merge` | Step 4 合并报告与 sources 到 result.json |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
