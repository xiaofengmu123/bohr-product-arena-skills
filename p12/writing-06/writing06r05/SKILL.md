---
name: defensive-prose-revision
description: >
  对照研究记录与编辑要求，清理科研稿件讨论部分中的冗余防御性表达：删去无据疑虑、
  先设立再否认的强主张与反复削弱已有发现的空泛退让，同时逐字保住非随机设计、阴性结果、
  研究明确报告的限制与作者的后续建议。核心保证：每处改动都有 locator + 逐字 quote 溯源，
  判定为“必要限定”的表述不被误删，改动留痕，产出完整修订稿与可复核的 result.json。
  适用于“去除稿件冗余防御性表达”类科研写作任务。
version: 1.0.0
---

# 去冗余防御性表达写作（defensive-prose revision）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“最小必要修改的事实可追溯改稿引擎”：只在给定材料内判定，把
“多余退让”与“必要限定”分开，交付完整修订稿 + 改动说明 + 材料依据。

- **何时使用**：当 `/input/case.json` 的任务属于“去除稿件中的冗余防御性表达 / 删去多余
  退让、留下必要限定”，目标是交付完整修订稿时触发。
- **不使用**：纯文献检索、无材料凭空写作、与改稿无关的通用问答。
- **相对基线 Agent 的增益**：判定分类表（无据疑虑/先立再否/空泛退让）、必要限定保护
  清单、逐条改动记录（locator + 逐字 quote）、防御性表达候选筛查、契约自检与降级。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单与约束）与
  `/input/task.md`；科研材料（研究记录、完整原稿、编辑要求）在 `/input/` 或
  `/input/materials/` 子目录，**不假设固定文件名**。
- PDF 用 `pdftotext -layout` 真实解析；解析失败标 `[无法解析]`，不凭文件名或领域标签
  补内容。
- 中间产物写 `/app/work/`；最终产物写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录下用相对路径 `scripts/main.py` 调用，路径参数
  以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`（DW02），顶层键 = `case_id` + output_contract 全部字段
（缺值 `null`/`[]`，未知键不改名不删）+ 固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- `result.text`：完整修订后的讨论正文（DW01 最终响应正文与之一致）；
- `evidence`：每条改动记录（id/action/original/revised/rationale/locator/quote）；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`；
- `sources` / `uncertainties` / `pending_human` / `degradations` / `errors` / `change_log`。

另交付 `/app/output/revision.md`（完整修订稿，Markdown）与 `/app/output/changes.md`
（主要改动说明 + 材料依据）。完整 schema 见 `references/conventions.md`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段
不得编造数据或改动依据。**

- **Step 0 读取与骨架**（0–3 分钟，约 3–6 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`/app/output/result.json`（status=partial）。
  空输入自动降级 `insufficient_evidence`，坏 JSON 降级 `input_error`。

- **Step 1 定位问题**（3–12 分钟，约 6–10 次请求）
  逐材料读取并抽取：原稿正文、研究记录中的事实/限制/阴性结果/作者建议、编辑要求。
  执行 `python3 scripts/main.py scan --draft <原稿或初稿路径> --work /app/work` 得到
  候选筛查（只提示，不删改），再按 `references/checklist.md` §A 判定表逐处归三类。

- **Step 2 最小必要修改**（12–30 分钟，约 10–18 次请求）
  写 `/app/output/revision.md`（完整修订稿）与 `/app/work/evidence.json`（每条改动含
  id/action/original/revised/rationale/locator/quote）；`keep`/`no_change` 也记录，说明
  为何不动。写 `/app/output/changes.md` 人类可读改动清单。

- **Step 3 证据与契约复核**（30–40 分钟，约 6–10 次请求）
  执行
  `python3 scripts/main.py evidence --evidence /app/work/evidence.json --input /input --work /app/work`
  再
  `python3 scripts/main.py check --result /app/output/result.json --draft /app/output/revision.md --work /app/work`
  修正未逐字命中的 original/quote、悬空标记、缺 locator。

- **Step 4 收口**（40–50 分钟，约 4–8 次请求）
  `python3 scripts/main.py merge --result /app/output/result.json --draft /app/output/revision.md \
  --evidence /app/work/evidence.json --input /input --work /app/work`
  把 evidence/check 报告合并回 result.json（自动回填 uncertainties、change_log，状态仅在
  无缺口时升 complete）；补 `pending_human`；最终响应输出完整修订稿正文。留 5–10 分钟余量，
  最后 `python3 scripts/main.py selfcheck` 通过后交付。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainties/pending_human/change_log
- [ ] 修订稿是完整可编辑章节稿，不是提纲或写作建议
- [ ] 三类多余防御（无据疑虑/先立再否/空泛退让）均处理到位，且不误删必要限定
- [ ] 数据/比较对象/阴性结果/非随机/报告限制/作者建议与材料逐字一致
- [ ] 每条改动有 locator + 逐字 quote，original 与原稿逐字命中，无悬空标记
- [ ] 摘要与结论、正文与方法步骤无冲突；待核清单已输出
- [ ] change_log 记录每次改动；未确认/冲突/缺数据如实写入 uncertainty/pending_human
- [ ] status 诚实：有缺口用 partial，不虚标 complete

完整清单与判定表见 `references/checklist.md`；schema 见 `references/conventions.md`；
自动校验用 `scripts/main.py`。

## 6. 降级策略

- 缺 PDF 解析/OCR：用可用工具；失败标 `[无法解析]`，不凭文件名或标签补写。
- 材料缺研究记录/编辑要求：按可用材料改，缺项标 `[缺失]` 并写 uncertainties。
- 原稿与材料冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 材料超长/格式不认识：按可用部分产出 partial，`degradations` 说明未处理部分。
- 脚本失败：保留已落盘骨架，手工补字段，`errors` 记录原因。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘 + 材料索引 |
| `scripts/main.py scan` | Step 1 防御性表达候选筛查（只提示，不删改） |
| `scripts/main.py evidence` | Step 3 改动记录逐字命中 + locator 校验 |
| `scripts/main.py check` | Step 3 result.json 契约与状态一致性检查 |
| `scripts/main.py merge` | Step 4 合并报告、回填证据与状态收口 |
| `scripts/main.py selfcheck` | 最小夹具全流程自检，退出码 0 为通过 |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema）、`references/checklist.md`（判定表与降级）。
