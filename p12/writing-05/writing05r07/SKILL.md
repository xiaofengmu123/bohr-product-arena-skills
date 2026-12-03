---
name: discussion-drafting
description: >
  在给定研究记录与“来源状态明确”的讨论提纲上起草科研论文讨论正文，并在起草与回读两个环节
  预防冗余防御性表达：区分研究事实、待核实问题、设计边界、阴性结果、真实限制与未来建议，
  禁止把待核实项写成研究缺陷、禁止无据退让已支持的发现、禁止凭空添加空泛设防。每个关键
  结论以 locator + 逐字 quote 溯源到材料；正文交付干净可编辑的讨论稿（不附来源表/自评表），
  result.json 留存证据映射、不确定项与改动记录。适用于科研写作讨论起草类任务。
version: 1.0.0
---

# 科研讨论正文起草（冗余防御性表达预防）

## 1. 角色与何时使用

本 Skill 把通用模型约束为“防御性表达受控的讨论正文起草引擎”：只用给定研究记录与提纲取事实，
起草时把三类内容分开——研究事实、待核实问题、未来建议——并对每句做回读审计，防止冗余防御。

- **何时使用**：当任务是把研究记录 + 讨论提纲起草成完整讨论正文，且目标产物是可继续编辑的
  讨论章节时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与讨论正文起草无关的通用任务。
- **相对基础 Agent 的增益**：五类证据分箱（fact/boundary/negative/open/future/limitation）、
  防御性表达审计（无据退让 / 待核实写成缺陷 / 空泛设防 / 疑似编造数值）、证据溯源
  （locator + 逐字 quote）、收口三查、改动留痕。

## 2. 输入契约

- 运行时读取 `/input/case.json`（案例材料、逐案说明、output_contract）与 `/input/task.md`
  （题目与评分/运行约定）；材料可能在 `/input/` 或 `/input/materials/` 子目录。
- 案例提供：研究记录、来源状态明确的讨论提纲、文体与字数范围要求。只允许用给定材料，
  **不得联网检索**。
- 文本按 `utf-8-sig` 读取并容错（BOM/坏编码/坏 JSON 均降级不崩溃）；单文件 >2MB 跳过并记录。
- 中间产物写 `/app/work/`；最终讨论正文与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录下以相对路径 `scripts/main.py` 调用，路径参数命令行
  传入（缺省 `/input`、`/app/output`、`/app/work`）。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部字段 + 固定附加字段：

- `case_id`：来自 case.json 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准，未知键不删不改名，缺值给 `null`/`[]`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `deliverable`：讨论正文路径 `/app/output/discussion.md`；
- `sources`：每条事实的来源（locator + 逐字 quote）；
- `uncertainty` / `pending_human`：待核实、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 ts/step/note。

主产物是**干净、完整、可编辑的讨论正文** `/app/output/discussion.md`：按案例指定的文体与字数
范围交付，保留 Markdown 层级；**正文不附来源表、证据映射表或自评表**（题目明确要求），溯源信息
全部放 result.json，正文内不出现 `[S:]`/`[C:]` 标记。完整 schema 见 `references/conventions.md`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段不得
编造数据、不得把未报告的信息写成具体缺陷、不得给有依据的发现加无据退让。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  落盘 `/app/work/material_index.json`、`contract_meta.json`、`/app/output/result.json`
  （status=partial，deliverable 未产出）。空输入自动降级为 `insufficient_evidence`。

- **Step 1 材料索引与五类分箱**（3–15 分钟，约 10–20 次请求）
  逐材料读取研究记录与提纲，把每条断言归入 `fact / boundary / negative / open / future /
  limitation` 五类之一，写回 `material_index.json` 的 `claims`（每条含 claim_id、kind、text、
  locator、逐字 quote）。提纲中“待核实 / 需检验 / 会不会还有别的因素”等条目归 `open`，
  不归 `limitation`。记录 `conflicts` 与 `gaps`；quote 取不到标 `[无法解析]`。

- **Step 2 起草讨论正文**（15–30 分钟，约 15–25 次请求）
  按文体与字数范围写 `/app/output/discussion.md`。写作规则：`fact` 直接陈述并保持材料支持的
  力度；`boundary` 表述为适用边界而非缺陷；`negative` 如实报告；`open` 用“尚需检验 / 有待
  进一步研究”等开放措辞；`future` 表述为后续工作；`limitation` 仅写材料真实报告的限制。
  缺项标 `[待确认]` 或 `[缺失]`，不硬填。

- **Step 3 防御性表达审计与回读修订**（30–40 分钟，约 8–12 次请求）
  执行 `python3 scripts/main.py audit --draft /app/output/discussion.md --index
  /app/work/material_index.json --work /app/work` 与 `python3 scripts/main.py evidence ...`。
  按报告逐条核对四类候选：①**无据退让**（已支持发现被弱化）恢复力度；②**待核实写成缺陷**
  （open 写成 limitation）改为开放问题；③**空泛设防**（无材料依据的“可能存在混杂”）删除或
  替换为材料报告的具体边界；④**疑似编造数值**回到材料核实。修订后重跑 audit 直至无候选。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py check --draft ... --index ... --result ...` 做三查，再执行
  `python3 scripts/main.py merge --result /app/output/result.json --work /app/work` 合并报告
  回填 sources/uncertainty/pending_human，状态由 partial 提升为 complete 当且仅当 deliverable
  已产出、无悬空、无缺 trace、无审计候选、契约字段已回填。手工补 pending_human；留 5–10 分钟
  余量。最终执行 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是“先落盘、再增量、终复核”。）

## 5. 自检清单（逐条对应评分维度）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log（S 复现记录）
- [ ] 正文是完整讨论章节稿，不是提纲、写作建议或素材堆叠（R4）
- [ ] 发现写清楚：每项事实/结论可从正文直接读出，适用范围明确（R2）
- [ ] 无冗余防御：无把待核实项写成缺陷、无无据退让、无空泛设防（R1）
- [ ] 必要边界保留：设计边界、阴性结果、真实限制已保留，未删除关键边界（R2）
- [ ] 每个数值/单位/样本量/显著性可在 material_index 逐字 quote 回溯（R3）
- [ ] 每条 claim 有 locator + 逐字 quote；正文无悬空 [S:]/[C:]/来源表/自评表（R3/S）
- [ ] 字数在案例指定范围内；文体、章节层级符合要求（R4）
- [ ] 冲突已并列来源并标 [冲突待确认]；待核项写入 uncertainty/pending_human（S 边界保护）
- [ ] change_log 记录每次改动；重复运行结果一致（S 复现记录）
- [ ] 未确认/冲突/缺数据已如实写入 limitations，无编造（S 边界保护）

完整清单与逐项处置动作见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略（缺什么标什么，绝不编造）

- 缺材料 / 空输入：写 `insufficient_evidence`，result.json 合法、退出码 0，不崩溃。
- 坏 JSON / 坏编码：捕获记录到 `errors`/`degradations`，继续处理其余材料。
- PDF/图表无法解析：用可用工具；失败标 `[无法解析]`，不凭文件名/标签补写。
- 文献取不到全文：仅用给定元数据，缺失字段写 `unknown`，不杜撰 DOI/卷期。
- 材料间冲突：并列各方 + 来源，标 `[冲突待确认]`；需取舍时显式声明依据。
- 字数/文体要求缺失：按可用部分产出 `partial`，写入 limitations。
- 超大文件：>2MB 跳过并记录到 `degradations`；目录深度/文件数超限同样记录。
- 写盘失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 脚本运行失败：不崩溃，写合法 result.json（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（含契约回填） |
| `scripts/main.py audit` | Step 3 防御性表达审计 |
| `scripts/main.py evidence` | Step 3 证据溯源校验（locator+quote、数值） |
| `scripts/main.py check` | Step 4 收口三查（契约/字数/溯源闭合） |
| `scripts/main.py merge` | Step 4 合并报告到 result.json |
| `scripts/main.py selfcheck` / `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

详见 `references/conventions.md`（schema）、`references/checklist.md`（清单与降级）。
