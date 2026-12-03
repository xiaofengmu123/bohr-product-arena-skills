---
name: scientific-discussion-drafting
description: >
  从科研记录与来源状态明确的讨论提纲起草论文讨论初稿。把每条材料断言分类为
  研究事实(FACT)/有据限制(LIMIT)/待核实问题(QUERY)/未来建议(FUTURE)/无据补写(UNSUPPORTED)，
  阻止把提纲里的待核实问题写成研究缺陷、阻止无据退让性措辞，保留阴性结果与设计边界，
  产出不附来源表与自评表、可直接编辑的讨论正文，并把溯源证据写入 result.json。
  适用于"讨论起草中的冗余防御性表达预防"类科研写作任务。
version: 2.1.0
---

# 科研讨论起草（claim-classified discussion drafting）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"分主张类别、可溯源、可回扫"的讨论起草引擎。

- **何时使用**：当 `/input/case.json` 的任务要求"根据研究记录 + 提纲，起草论文讨论部分
  初稿"，且强调分清研究事实、待核实问题、未来建议时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与讨论起草无关的通用任务。
- **相对基础 Agent 的增益**：主张分类账（claim ledger）、待核实→缺陷的防御性回扫、
  无据退让检测、阴性结果保真、正文与溯源分离（正文干净、证据只进 result.json）。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料清单与约束）与
  `/input/task.md`（题目与评分约定）；若 `/input/common/output-requirements.md` 存在，
  一并读取并以其为准补充 `output_contract`。
- 科研材料按题面提供，可能在 `/input/`、`/input/materials/`、`/input/cases/C0X/`；
  PDF/图片需真实解析（`pdftotext`/渲染/OCR），**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。**全程不得联网。**

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段（schema 见 `references/conventions.md`）：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准，**原样回填全部键**，
  不改名、不删未知键，缺值给 `null`/`[]`；未定义时默认 `deliverable`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`；
- `sources`：每条事实/限制的溯源（`claim_id` + `kind` + `locator` + `quote`）；
- `uncertainty` / `pending_human`：未确认、冲突、缺失、防御性表达问题、需人工确认项；
- `change_log`：每次改动的 `ts`/`step`/`note`；另含 `errors`/`degradations`/`runtime`。

主产物为 `/app/output/discussion.md`：完整可编辑讨论正文，保留 Markdown 层级与图注编号。
**正文不附来源表、不自评、不贴 `[S:]`/`[C:]` 标记**；溯源证据只写入 `result.json` 的
`sources` 与 `/app/work/claim_ledger.json`。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 result.json 骨架与主张分类账，之后只做增量改进；任何阶段
不得编造数据或引用。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`（及 `output-requirements.md`）；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/claim_ledger.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial）。空输入时脚本自动降级为 `insufficient_evidence`。

- **Step 1 主张分类账**（3–15 分钟，约 10–20 次请求）
  逐材料抽取关键断言，写入 `claim_ledger.json` 的 `claims`，每条含 `kind`（FACT/LIMIT/
  QUERY/FUTURE/UNSUPPORTED）、`locator` + **逐字 quote**；提纲中的待核实问题一律标 `QUERY`；
  记录 `conflicts` 与 `gaps`。quote 取不到标 `[无法解析]`。

- **Step 2 起草讨论**（15–30 分钟，约 15–25 次请求）
  按 output_contract 的文体与字数写 `/app/output/discussion.md`：FACT 直接陈述、LIMIT 保真、
  QUERY 作开放问题或未来方向、FUTURE 入未来方向；**不把 QUERY 写成既成缺陷，不无据退让**；
  正文保持干净，缺项标 `[缺失]`/`[待确认]`。

- **Step 3 防御性回扫与复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py scan --draft /app/output/discussion.md \
  --ledger /app/work/claim_ledger.json --work /app/work`；再执行
  `python3 scripts/main.py check --draft /app/output/discussion.md \
  --ledger /app/work/claim_ledger.json --result /app/output/result.json --work /app/work`。
  按报告回改：`query_inflated_to_defect`/`unsupported_defect`/`unsupported_hedge` 必须清零。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  补全 `sources`/`uncertainty`/`pending_human`，执行
  `python3 scripts/main.py merge --result /app/output/result.json \
  --draft /app/output/discussion.md --work /app/work`
  合并报告、自动回填并定状态（无 high 级发现且 deliverable 非空才 `complete`）；
  留 5–10 分钟余量。最终 `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终回扫"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 正文是完整可编辑讨论，不是提纲/建议/素材堆叠；字数与文体达标
- [ ] 提纲中每个待核实问题仍为开放问题，未被写成"本研究未能排除/控制/考虑 X"
- [ ] 每处"可能/不排除/尚不清楚"都能指回 LIMIT/QUERY 账本条目，无无据退让
- [ ] 阴性结果、样本量、随访期、设计边界等限制保留且不扩写；未来建议入未来方向
- [ ] 每个数值/单位/样本量/结论在账本有 locator + 逐字 quote，结论强度与材料一致
- [ ] 正文无 `[S:]`/`[C:]`、无来源表、无自评表；溯源只进 result.json
- [ ] 改动留痕（change_log）；未确认/冲突/缺数据写入 uncertainty/pending_human 与 limitations

完整清单见 `references/checklist.md`；自动校验用 `scripts/main.py scan/check/merge/selfcheck`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败标 `[无法解析]`，不凭文件名/标签补写。
- 文献取不到全文：仅用给定元数据，缺失字段写 `unknown`，不杜撰 DOI。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 提纲来源状态不明：按 `QUERY` 处理，不默认成既成事实或既成缺陷。
- 缺图注 / 材料超长 / 格式不认识：按可用部分产出 `partial`，写入 limitations。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 输入为空 / 坏 JSON / 坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 |
| `scripts/main.py scan` | Step 3 防御性表达扫描（待核实→缺陷 / 无据退让 / 正文标记） |
| `scripts/main.py check` | Step 3 契约/字数/溯源一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json，自动回填并定状态 |
| `scripts/main.py selfcheck` / `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema 与分类学）、`references/checklist.md`（清单与降级）。
