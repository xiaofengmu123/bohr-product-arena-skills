---
name: de-hedge-revision
description: >
  对照研究记录与编辑要求，清理科研讨论稿中的无据疑虑、先立后否与空泛退让，同时保住
  数据、比较对象、阴性结果、真实限制、忠实翻译与授权范围。每处保留或删改都落到
  locator + 逐字 quote 的统一证据项，交付干净可编辑的完整修订稿、改动说明与可复核
  result.json。适用于"去除冗余防御性表达 / 去退让润色"类科研写作任务。
version: 2.0.0
---

# 科研稿去冗余防御性表达（de-hedge revision）

## 1. 角色与何时使用

把模型约束为"**只删有据可判为多余的退让，绝不动事实、必要限定与授权边界**"的去退让修订引擎。

- **何时使用**：`/input/case.json` 的任务是科研讨论稿的去冗余防御性表达，需交付完整修订稿 + 改动说明 + 可复核产物时触发。
- **不使用**：纯问答、无材料凭空改写、要改变研究设计或补做实验、超出编辑要求授权范围的任务。
- **核心增益**：三问判定（有无依据 → 是否多余 → 是否授权）、逐句分类、证据强度校准、改动双向溯源、边界保护清单、改动留痕。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务说明、output_contract、编辑要求）与 `/input/task.md`（题目与运行约定）。
- 材料在 `/input/` 或 `/input/materials/`，**不假设固定文件名**；研究记录、完整原稿、编辑要求按题面给出。
- PDF/图片表格需真实解析（`pdftotext`/渲染/OCR），失败标 `[无法解析]`，**不凭文件名或领域标签补写**。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录用相对路径 `scripts/main.py` 调用。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层 = `case_id` + 题面 output_contract 全部字段（缺值给 `null`/`[]`，不改名不删键）+ 固定附加字段：

- `case_id`：取 case.json 的 `id`/`case_id`/`caseId`，缺省用输入目录名；
- `result.text`：**完整修订讨论正文**（干净可编辑 Markdown，不带内联标记）；
- `result.revision_notes`：主要改动说明及材料依据，每处改动内联 `[R:rev_id]`；
- `evidence.items`：统一证据项数组，每条含 `id/kind/decision/locator/quote/revised/basis_kind/basis_locator/basis_quote/rationale`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties` / `sources` / `change_log` / `errors` / `degradations`。

**最终响应正文 = `result.text`**（DW01 主产物）；`result.json` 是配套可复核交付（DW02）。二者正文一致，JSON 只多证据与元数据。证据项 schema 与 `basis_kind` 语义见 `references/rules.md`。

## 4. 执行流程（预算 900 秒 / 64 请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 result.json 骨架（status=partial）与材料索引，之后只做增量改进；任何阶段不得编造数据、不得删除必要限定。**

- **Step 0 读取与骨架（0–3 分钟，4–8 次请求）**：读 case.json、task.md，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`（partial）。空输入自动降级 `insufficient_evidence`。
- **Step 1 逐句分类（3–15 分钟，10–20 次请求）**：按 `references/rules.md` 三问判定，把原稿按句切分，对每处防御性表达判 `kind`（无据疑虑/先立后否/空泛退让/必要限定/阴性结果/忠实翻译/授权外），写回 `material_index.json` 的 `claims`（每条含 locator + 逐字 quote）。
- **Step 2 最小必要修订（15–35 分钟，15–25 次请求）**：写 `result.text`（干净正文）与 `result.revision_notes`（`[R:rev_id]` + 依据）；缺项标 `[缺失]`/`[待确认]`，不硬填。原稿已合适时保持原样——修改量不代表质量。
- **Step 3 证据复核（35–45 分钟，8–12 次请求）**：执行
  `python3 scripts/main.py evidence --result /app/output/result.json --work /app/work`，
  再执行 `python3 scripts/main.py check --result /app/output/result.json --work /app/work`。修正悬空标记、缺 locator/quote、quote 与材料不匹配、误删阴性结果/必要限定。
- **Step 4 收口（45–50 分钟，5–8 次请求）**：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work` 合并报告、回填 status/sources/verification；手工补 `uncertainties`；执行 `python3 scripts/main.py selfcheck`（退出码 0）后交付，留 5–10 分钟余量。

（时间为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 合法可解析，含 case_id + result.text + evidence + status + uncertainties + sources + change_log（R4/S 复现）
- [ ] result.text 是**完整可编辑修订稿**，非提纲/建议/素材，无 `[E:]`/`[R:]` 内联标记污染正文（R4）
- [ ] 无据疑虑/先立后否/空泛退让已按三问判定处理；阴性结果与 supported_limit 未误删（R1）
- [ ] 数值/单位/样本量/比较对象/阴性结果/设计描述/作者建议可在材料回溯（R2/R3）
- [ ] 每条 evidence 有 locator + 逐字 quote + 依据（reported 有 basis_quote；not_reported 有 rationale）；无悬空 `[R:]`（R3）
- [ ] 授权范围外文本未改、忠实翻译未改原意；每处改动说明覆盖依据（R4/S 边界保护）
- [ ] 摘要-正文、正文-图注、方法-步骤无未说明冲突；冲突标 `[冲突待确认]`（R2）
- [ ] change_log 从骨架到成稿留痕；未确认/冲突/缺数据/缺软件如实写入 uncertainties 与 degradations（S 复现）
- [ ] `python3 scripts/main.py selfcheck` 退出码 0

## 6. 降级策略

| 情况 | 处置 |
|-|-|
| 缺 PDF 解析/OCR | 用可用工具；失败标 `[无法解析]`，不凭文件名/标签补写 |
| 材料缺数据 | 正文标 `[缺失]`/`[待确认]`，写入 uncertainties，不杜撰数值 |
| 材料间冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 原稿已合适 | 保持原样，revision_notes 写"无必要修改"及核对依据 |
| 授权范围外文本 | 不修改，revision_notes 注明"授权外保留" |
| 脚本失败 | 保留骨架，手工补字段，如实记录 errors；不伪造状态 |
| 空输入/坏 JSON/坏编码 | 脚本不崩溃，写合法 result（insufficient_evidence/input_error） |

## 7. 脚本与文件

| 路径 | 用途 |
|-|-|
| `scripts/main.py init/evidence/check/merge/selfcheck` | 骨架落盘 / 证据溯源校验 / 一致性检查 / 合并收口 / 自检 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用，纯标准库） |
| `scripts/selftest.py` | 最小夹具全流程自检，退出码 0 通过 |
| `references/rules.md` | 三问判定、类别→处置、证据强度、schema、边界保护、降级细则 |
