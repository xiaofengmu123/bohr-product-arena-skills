---
name: discussion-drafting
description: >
  从研究记录与来源状态明确的讨论提纲起草科研论文 Discussion（讨论）正文：把“研究发现 /
  待核实问题 / 未来建议 / 真实限制”四类内容分开，主张力度与证据匹配，防御性表达只保留
  有据可查的必要限定，正文交付为可继续编辑的干净稿件，事实溯源写入 result.json 证据表
  而非正文。适用于“讨论起草中的冗余防御性表达预防”类科研写作任务；不适用于无材料凭空
  写作、纯文献检索或与讨论正文无关的通用任务。
version: 2.0.0
---

# 科研讨论起草（findings-first, limits-evidenced）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“分清事实、待核问题与建议的讨论起草引擎”：只在给定研究记录与
提纲内取事实，逐条记 locator + 逐字 quote，产出主张有据、边界清楚的完整讨论正文。

- **何时使用**：`/input/case.json` 的任务属于“从研究记录 + 讨论提纲起草讨论正文”，且要
  交付可继续编辑的完整讨论时触发。
- **不使用**：无材料凭空写作、纯问答、改写整篇论文其他章节、与讨论正文无关的通用任务。
- **相对基础 Agent 的增益**：四类内容分层（finding/question/suggestion/limitation）、
  证据力度→用词阶梯、防御性表达候选审计、契约原样回填、确定性收口。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、案例材料与逐案说明）与
  `/input/task.md`（题目与评分/运行约定）。
- 研究记录、提纲、文体/范围要求可能**内嵌在 case.json 顶层键**，也可能在 `/input/` 或
  `/input/materials/` 独立文件；先跑 `init` 看 `case_keys` 与 `materials` 摘要再定位，
  **不依据文件名或领域标签补造数据**。PDF 用 `pdftotext`/渲染解析，图片表格用 OCR/渲染。
- 中间产物写 `/app/work/`；最终正文与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段**
（原样回填，缺值给 `null`/`[]`，不改名、不删未知键）+ 固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认 `deliverable`、
  `fact_source_map`、`version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error`，与实际完成度一致；
- `sources`：每条事实/限制的来源（locator + 逐字 quote）；
- `uncertainty` / `pending_human`：冲突、缺口、未处置审计候选、需人工确认项；
- `change_log`：每次改动的 ts/step/note；`errors`：脚本/解析失败记录。

主正文作为可编辑 Markdown 写 `/app/output/discussion.md`。**正文不附来源表、不附自评表、不内嵌
`[S:]`/`[C:]` 标记**——所有溯源写入 `result.json` 与 `/app/work/material_index.json`，正文保持干净。
完整 schema 见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段
不得编造数据、数值、引文或结论。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读取 case.json、task.md；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，deliverable 未产出）。空输入自动降级为 `insufficient_evidence`。

- **Step 1 材料索引与四类分层**（3–12 分钟，约 8–14 次请求）
  逐材料读取，抽取关键断言/数值/单位/样本量/图注/阴性结果，写回 `material_index.json`
  的 `claims`：每条含 `id`、`class`（established/unverified/future/limit）、`layer`、
  `statement`、`locator` + **逐字 quote**、`evidence_level`、`disposition`。quote 必须是
  材料原文字串，取不到标 `[无法解析]`；冲突记 `conflicts`，缺口记 `gaps`。跑
  `python3 scripts/main.py ledger --index /app/work/material_index.json` 通过再进入下一步。

- **Step 2 撰写讨论正文**（12–25 分钟，约 12–18 次请求）
  按 output_contract 与题面文体/字数范围写 `/app/output/discussion.md`：先陈述研究发现
  （动词匹配证据力度），再写真实边界与阴性结果，待核问题写为开放问题，未来建议单独成句；
  不把提纲的“会不会还有别的因素”写成已存在缺陷，不加无据退让。正文干净、完整、可编辑。

- **Step 3 防御性表达审计**（25–38 分钟，约 6–10 次请求）
  执行
  `python3 scripts/main.py audit --draft /app/output/discussion.md --index /app/work/material_index.json --work /app/work`
  对每个候选逐条填 `agent_class`（necessary_limit / reframe_question / reframe_suggestion /
  remove_defensive / keep），按结论改写正文；再执行
  `python3 scripts/main.py ledger --index /app/work/material_index.json`
  确认台账无悬空 locator/quote。

- **Step 4 收口**（38–48 分钟，约 4–7 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  把正文/台账/审计回填 result.json（自动回填 deliverable/sources/uncertainty；status 在
  正文已产出且台账无硬伤时提升为 complete，审计中仍未处置的候选写入 pending_human 供作者
  复核，不阻塞 complete）；再手工补 pending_human/limitations，留 5–10 分钟余量。最终执行
  `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/change_log
- [ ] 正文是完整可编辑讨论章节稿，不是提纲、写作建议或素材堆叠；符合文体与字数范围
- [ ] 每个数值/单位/样本量/阴性结果可在 material_index 逐字回溯（locator+quote）
- [ ] 每条 unverified 写为开放问题、future 写为建议、limit 保留为边界，无三者混写
- [ ] 正文无来源表/自评表；所有溯源只在 result.json 与台账中
- [ ] 审计候选逐条复核：有据限制保留、待核问题改写为开放问题、无据退让删除或改为事实；
      未处置候选列入 pending_human 供作者确认
- [ ] 摘要/正文与材料无冲突；冲突与缺口已写入 uncertainty；改动留痕（change_log）
- [ ] 未确认/缺数据/缺软件如实写入 uncertainty/pending_human 与 limitations，无编造

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 材料缺失/空输入：`insufficient_evidence`，不写示例填充。
- 坏 JSON/坏编码：捕获并写 `errors`，继续处理其余材料，不崩溃。
- 提纲来源状态不明：该条归 `unverified`，写为待核问题，不写成缺陷。
- 文体/字数范围缺失：用通用学术讨论结构，`version_limits` 标 `null`。
- 材料间冲突：并列各方 + locator，标 `conflict`；取舍时显式声明依据。
- 引文/DOI 缺失：写 `unknown`，不杜撰。
- 脚本运行失败：保留已落盘骨架，手工补字段，失败原因写 `errors`。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 |
| `scripts/main.py ledger` | Step 1/3 台账校验（locator+quote+四类分层） |
| `scripts/main.py audit` | Step 3 防御性表达候选定位 |
| `scripts/main.py merge` | Step 4 合并收口、判定 status |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema/用词阶梯）、`references/checklist.md`（清单与降级）。
