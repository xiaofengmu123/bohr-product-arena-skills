---
name: hedging-cleanup
description: >
  在给定科研材料（研究记录、完整原稿、编辑要求）上，去除稿件讨论部分中的冗余防御性表达——
  无据疑虑、先设立再否认的强主张、反复削弱已有发现的空泛退让；同时逐字保留非随机设计、阴性结果、
  已报告限制、关键数据、忠实翻译与授权范围。每条改动以 locator + 逐字 quote 溯源到材料，
  产出可编辑的完整修订稿、改动说明与可复核的 result.json；同一输入两次运行产物一致。
version: 1.0.0
---

# 去除冗余防御性表达（deterministic hedging cleanup）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"证据导向的最小必要改稿引擎"：**删去多余退让，留下必要限定**。

- **何时使用**：`/input/case.json` 的任务为科研写作中的讨论部分去冗余防御性表达（修订而非生成），
  且需交付完整修订稿 + 改动说明时触发。
- **不使用**：从零写论文、纯文献检索、无材料凭空写作、与稿件修订无关的通用任务。
- **相对基础 Agent 的增益**：三类冗余的确定性定位、受保护边界的逐字校验、改动-材料逐条溯源、
  状态诚实降级、同输入两次运行结果一致。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、`output_contract`、材料清单）与 `/input/task.md`。
- 科研材料在 `/input/` 或 `/input/materials/`；**不假设固定文件名**，PDF 需真实解析
  （pdftotext/渲染/OCR），图片表格用 OCR/渲染，不凭文件名或领域标签补造数据。
- 中间产物写 `/app/work/`，最终产物写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录 `/skills/weekly-skill` 下用相对路径调用。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + **output_contract 全部字段** + 固定字段：

- `case_id`：来自 `case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段原样回填（缺值给 `null`/`[]`，不改名、不删键；与固定字段重名以实际值为准）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `result.text` / `result.path`：完整修订稿正文（DW01 主产物）；
- `evidence` / `sources`：每条改动及材料依据（ref_id + locator + 逐字 quote）；
- `uncertainties` / `uncertainty` / `pending_human`：未确认、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 ts/step/note（ts 确定性，非墙钟）。

主产物为可编辑 Markdown：`/app/output/revised.md`（完整修订稿）与
`/app/output/change_notes.md`（主要改动说明及材料依据）。完整 schema 见 `references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `material_index.json`、`contract_meta.json`、`result.json`（status=partial）。
  空输入自动降级为 `insufficient_evidence`，坏 JSON 为 `input_error`。

- **Step 1 边界抽取与候选扫描**（3–12 分钟，约 8–15 次请求）
  逐材料读取，抽取必须保留项写 `/app/work/protected_items.json`（非随机设计、阴性结果、
  已报告限制、关键数据/比较对象/单位/样本量、忠实翻译与授权外文本、作者后续建议；每条含
  locator + 逐字 quote）。定位原稿位置后执行
  `python3 scripts/main.py scan --draft <原稿路径> --work /app/work`
  得到候选冗余表达清单；**仅作标记，逐条对照材料判定，不自动删除**。

- **Step 2 制定并执行修订**（12–30 分钟，约 15–25 次请求）
  按三类冗余（无据疑虑/先设后否/空泛退让）写 `/app/work/edit_plan.json`（每条改动含
  original/revised/reason/evidence）；据此写 `/app/output/revised.md` 与
  `/app/output/change_notes.md`。保留类永不自动删除；对照材料确认原稿合适时 `edits` 可为空。

- **Step 3 证据与一致性复核**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py evidence --draft <原稿路径> --index /app/work/material_index.json --work /app/work`；
  再执行 `python3 scripts/main.py check --draft /app/output/revised.md --index /app/work/material_index.json --result /app/output/result.json --work /app/work`。
  按报告修正悬空来源、空 quote、受保护内容缺失、改动说明未覆盖。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  自动回填 evidence/sources/uncertainty/change_log，状态在无 violation 且产物齐备时提升为
  complete；手工补 `pending_human` 与 `limitations`；留 5–10 分钟余量。最终执行
  `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 三类冗余（无据疑虑/先设后否/空泛退让）逐条定位并最小必要修改，不误删必要限定
- [ ] 非随机设计、阴性结果、已报告限制、关键数据、忠实翻译与授权外文本逐字保留（protected_items 校验通过）
- [ ] 每条改动有 original（稿内逐字）+ evidence（locator + 逐字 quote）；无悬空、无空 quote、无重复 id
- [ ] 修订稿是完整可编辑章节稿，改动说明逐条对应改动 id 并给材料依据
- [ ] status 与实际完成度一致；缺项已显式标注，无编造
- [ ] change_log 从骨架到成稿留痕，ts 确定性（非墙钟）
- [ ] 同一输入两次运行产物一致（selftest 通过）；跨 C01—C03 同流程复用

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败把该材料标 `[无法解析]`，不凭文件名或标签补写。
- 材料缺失/全部跳过：`status=insufficient_evidence`，写入 `degradations`。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 找不到逐字 quote：`evidence` 记 violation，`status=partial`，不硬填。
- 超长/格式不认识：按可用部分产出 partial，写 limitations 说明未处理部分。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（material_index + result.json） |
| `scripts/main.py scan` | Step 1 候选冗余表达确定性扫描 |
| `scripts/main.py evidence` | Step 3 改动依据校验（locator + 逐字 quote） |
| `scripts/main.py check` | Step 3 边界保护与一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告到 result.json |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |
| `scripts/selftest.py` | 自检（含确定性双跑一致），退出码 0 为通过 |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
