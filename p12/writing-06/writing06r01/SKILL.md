---
name: defensive-expression-revision
description: >
  对照研究记录与编辑要求，定位科研讨论稿中的无据疑虑、先立后否与空泛退让，
  在保留必要科学限定、阴性结果、忠实翻译与授权范围的前提下做最小必要修订。
  每条结论挂 [E:claim_id]、每处改动挂 [R:rev_id]，并写入 locator + 逐字 quote
  的细粒度 evidence_map（含 basis_kind 区分 reported / not_reported / conflict），
  交付干净可编辑的完整修订稿、改动说明及可逐条复核的 result.json。
  适用于"去除冗余防御性表达 / 去退让润色"类科研写作任务。
version: 1.1.0
---

# 科研稿去冗余防御性表达（evidence-traced de-hedging）

## 1. 角色与何时使用

本 Skill 把模型约束为"事实可追溯的去退让修订引擎"：**只删有据可判为多余的退让，绝不动数据、
比较对象、阴性结果、真实限制与授权范围**。每处保留与每处删除都落到材料的 locator + 逐字 quote，
产出可编辑修订稿与可复核的 result.json。

- **何时使用**：`/input/case.json` 任务属于科研讨论稿的去冗余防御性表达（无据疑虑、先立后否、
  空泛退让），需要交付完整修订稿 + 改动说明时触发。
- **不使用**：纯问答、无材料凭空改写、与去退让无关的通用润色、要改变研究设计或补做实验的任务。
- **相对基础 Agent 的增益**：逐句分类判据、证据强度校准、改动双向溯源（原文 quote → 依据 quote）、
  边界保护清单、缺项/冲突显式标注、改动留痕。

## 2. 输入契约

- 运行时读 `/input/case.json`（任务说明、output_contract、材料清单、编辑要求）与 `/input/task.md`
  （题目与运行约定）；材料在 `/input/materials/` 或 `/input/` 下，**不假设固定文件名**。
- 研究记录 / 完整原稿 / 编辑要求按题面给出；PDF 用 `pdftotext`/渲染/OCR 真实解析，图片表格用
  OCR/渲染，**不凭文件名或领域标签补写数据**。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录用相对路径 `scripts/main.py` 调用。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 字段 + 固定附加字段：

- `case_id`：取 `/input/case.json` 的 `id`/`case_id`/`caseId`，缺省用输入目录名；
- `result.text`：**完整修订讨论正文**（干净可编辑 Markdown，不带内联标记）；
- `result.revision_notes`：主要改动说明及材料依据，每处改动内联 `[R:rev_id]`；
- `evidence.map`：每条结论的溯源（claim_id / kind / locator / quote / strength / action）；
- `evidence.revisions`：每处改动的双向溯源（original_quote → basis_quote，含 category、decision）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `uncertainties` / `sources` / `change_log` / `errors` / `degradations`。

**最终响应正文 = `result.text` 的完整修订讨论正文**（DW01 主产物，可编辑 Markdown）；
`result.json` 是配套的可复核交付（DW02）。二者内容一致，JSON 只多证据与元数据。

完整 schema 与 `basis_kind` 语义见 `references/schema.md`；判定规则见 `references/decision-rules.md`。

## 4. 执行流程（预算 900 秒 / 64 请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得
编造数据、不得删除必要限定。**

- **Step 0 读取与骨架（0–3 分钟，约 4–8 次请求）**：读 case.json、task.md，执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，text 未产出）。空输入自动降级为 `insufficient_evidence`。

- **Step 1 材料索引与逐句分类（3–15 分钟，约 10–20 次请求）**：逐材料读取；把原稿按句切分，
  对每句防御性表达判定类别（`unsupported_doubt` / `overclaim_retract` / `vague_hedge` /
  `supported_limit` / `negative_result` / `faithful_translation` / `out_of_scope`），
  写回 `material_index.json` 的 `claims`（**每条含 locator + 逐字 quote**）；记录 `conflicts` 与 `gaps`。
  quote 必须是材料原文字串，取不到标 `[无法解析]`。

- **Step 2 最小必要修订（15–35 分钟，约 15–25 次请求）**：按判定规则改稿，写
  `result.text`（干净正文）与 `result.revision_notes`（每处改动 `[R:rev_id]` + 依据）；
  缺项标 `[缺失]`/`[待确认]`，不硬填。保持原样也是合法结果——修改量不代表质量。

- **Step 3 证据复核（35–45 分钟，约 8–12 次请求）**：执行
  `python3 scripts/main.py evidence --result /app/output/result.json --work /app/work`，
  再执行 `python3 scripts/main.py check --result /app/output/result.json --work /app/work`。
  按报告修正悬空标记、缺 locator/quote、quote 与材料不匹配、误删阴性结果/必要限定。

- **Step 4 收口（45–50 分钟，约 5–8 次请求）**：执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work` 合并报告
  并自动回填 status/sources/verification；手工补 `uncertainties`/`pending_human`；
  最终执行 `python3 scripts/main.py selfcheck`（退出码 0）后交付，留 5–10 分钟余量。

（时间为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + result.text + evidence + status + uncertainties + sources + change_log，JSON 可解析
- [ ] result.text 是**完整可编辑修订稿**，不是提纲/建议/素材堆叠，无 `[E:]` 内联标记污染正文
- [ ] 每个数值/单位/样本量/比较对象/阴性结果/研究设计描述/作者建议可在材料回溯（R2/R3）
- [ ] 每条 claim 有 locator + 逐字 quote；每处 revision 有 original_quote + basis（locator + quote 或
      `basis_kind=not_reported` 的显式说明）；无悬空 `[R:]`/`[E:]` 标记（证据溯源强化核心）
- [ ] 无据疑虑/先立后否/空泛退让已按 `decision-rules.md` 判定处理；阴性结果与 supported_limit 未误删（R1）
- [ ] 授权范围外文本未改动；忠实翻译未改写原意；改动说明覆盖每处修改及材料依据（R4/S 边界保护）
- [ ] 摘要-正文、正文-图注、方法与步骤无未说明冲突；冲突标 `[冲突待确认]`
- [ ] change_log 记录从骨架到成稿的每次改动；未确认/冲突/缺软件/缺数据如实写入 uncertainties 与 degradations
- [ ] `python3 scripts/main.py selfcheck` 退出码 0

完整逐项处置见 `references/decision-rules.md`；自动校验见 `scripts/selftest.py`。

## 6. 降级策略

| 情况 | 处置 |
|-|-|
| 缺 PDF 解析/OCR | 用可用工具；失败把该材料标 `[无法解析]`，不凭文件名/标签补写 |
| 材料缺某项数据 | 正文标 `[缺失]`/`[待确认]`，写入 uncertainties，不杜撰数值 |
| 材料间数值/口径冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据 |
| 原稿已合适 | 保持原样，revision_notes 写明"无必要修改"及核对依据，不算低质量 |
| 授权范围外文本 | 不修改，写入 revision_notes 说明"授权外保留" |
| 脚本运行失败 | 保留已落盘骨架，手工补字段，如实记录到 errors；不伪造状态 |
| 空输入 / 坏 JSON / 坏编码 | 脚本不崩溃，写合法 result（insufficient_evidence / input_error） |

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote+双向依据） |
| `scripts/main.py check` | Step 3 正文/阴性结果/边界/收口一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告、自动回填 status/sources/verification |
| `scripts/main.py selfcheck` | 最小夹具全流程自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/schema.md`（result.json/evidence_map schema）、`references/decision-rules.md`
（判定规则与清单）。
