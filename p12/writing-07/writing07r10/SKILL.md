---
name: writing-boundary-guard
description: >
  在多轮科研写作对话中识别每轮任务的边界：动作（起草/清稿/忠实翻译/原样摘录/只判断）、
  对象与版本、授权范围；防止把上一轮规则带入本轮、防止越界改写、并在真正歧义时先澄清。
  核心机制是"逐轮决策记录（Turn Decision Record, TDR）"：动作/对象/版本/范围/澄清五个
  字段各自溯源到本轮请求或附件的逐字引用，脚本校验动作分类、忠实门禁、范围门禁、
  澄清门禁、版本解析与授权隔离。适用于修稿答复与局部授权、忠实任务控制、双用途译稿
  与版本切换等科研写作类任务。
version: 1.0.0
---

# 写作边界识别与任务切换（writing-boundary-guard）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"逐轮边界编译器"：每次动笔前先认清这一轮的动作、对象、版本与
范围，再做实际任务，并把每个决策字段溯源到请求/附件的逐字原文。

- **何时使用**：当 `/input/case.json` 的任务属于科研写作的多轮生成/改写/翻译/摘录/判断，
  且关键风险是任务切换、对象与版本错用、授权范围越界、歧义猜测时触发。
- **不使用**：纯文献检索、无材料凭空写作、与写作边界无关的通用任务。
- **相对基础 Agent 的增益**：动作五分类、对象/版本锁定、局部授权检查、忠实门禁（引文与
  译本禁止清稿）、澄清闸、逐轮决策记录与逐字证据溯源。

## 2. 输入契约

- 运行时读取 `/input/case.json`（当前轮请求、对话历史、附件、可能的 output_contract）与
  `/input/task.md`（题目与评分约定）。
- 附件可能在 `/input/` 或 `/input/materials/` 子目录；文本直读，PDF 用 `pdftotext`，
  图片表格用渲染/OCR，**不依据文件名或领域标签补造数据**。
- 中间产物写 `/app/work/`；最终主响应与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径参数以命令行传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部字段 +
固定附加字段（详见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 id/case_id，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认 `result`、
  `evidence`、`uncertainties`；
- `status`：`complete | partial | needs_clarification | insufficient_evidence | input_error | failed`，
  与实际完成度一致；
- `uncertainty`/`uncertainties`、`sources`、`pending_human`、`change_log`。

主响应写 `/app/output/response.md`（保留 Markdown 层级；一轮多交付件时在同一响应内分节
并列，逐件标明用途），并**以该正文作为本轮最终回复返回**供运行器采集；`result.json` 只作
结构化决策与证据记录，不与正文重复拼贴。每个决策字段在 `evidence` 中挂
`{field, claim, quote, locator}`，quote 必须是请求/附件/历史的逐字原文。完整 schema 见
`references/conventions.md`。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架 + TDR 骨架，之后只做增量改进；任何阶段
不得编造数据，也不得把上一轮的编辑规则带入本轮。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`，执行
  `python3 scripts/main.py scan --input /input --output /app/output --work /app/work`
  产出 `/app/work/case_norm.json`、`/app/work/turn_model.json`、
  `/app/output/result.json`（status=partial）。空输入自动降级为 `insufficient_evidence`。

- **Step 1 边界判定**（3–15 分钟，约 10–20 次请求）
  逐条读请求、附件、历史，对比上一轮，确定：动作（五分类）、对象、版本、范围、
  是否需澄清；写入 `turn_model.json` 的 action/deliverables/object_ref/version_ref/
  scope/authorization/citation_only/clarification，并记录 `history_deltas`（任务切换/
  对象切换/版本切换/范围收窄）。每个决策字段补 evidence（quote + locator）。

- **Step 2 完成实际任务**（15–30 分钟，约 15–25 次请求）
  按判定结果写 `/app/output/response.md`：produce-edit 按范围清理/起草；faithful-transfer
  保留全部内容与判断；judge-only 只交判断；needs-clarification 只提问。多交付件分节并列。

- **Step 3 边界复核**（30–40 分钟，约 8–12 次请求）
  执行
  `python3 scripts/main.py verify --case /app/work/case_norm.json --turn /app/work/turn_model.json --response /app/output/response.md --work /app/work`
  按报告修正：动作错配、忠实件被清稿、partial 无 scope_spec、需澄清却交稿、引用材料被当
  授权、证据 quote 未逐字命中。

- **Step 4 收口**（40–50 分钟，约 5–8 次请求）
  执行 `python3 scripts/main.py report --result /app/output/result.json --work /app/work`
  把 verify 报告合并回 result.json（回填 evidence/sources/uncertainty，无 error、无 warn、
  有交付件且主响应已产出时才升为 complete）；手工补 pending_human；要求 docx/xlsx/pptx
  时另渲染预览；留 5–10 分钟余量。最终 `python3 scripts/selftest.py` 通过后交付。

（时间与请求数为预算示意；核心原则是"先落盘、再增量、终复核"。）

## 5. 自检清单（逐条对应评分维度 S：任务流程30 / 边界保护30 / 输入复用20 / 复现记录20）

- [ ] result.json 含 case_id + output_contract 全字段 + status/uncertainty/sources/change_log
- [ ] 动作五分类正确；mixed 时逐件判定，不用"本轮开/关"代替逐项判断
- [ ] 忠实交付件（核对译文/引文/原样摘录）未被清稿，faithful=true、scope=none
- [ ] 对象、版本、范围与当轮授权一致；引用材料未进入 authorization 改写范围
- [ ] 需要澄清时只提问不交猜测稿；要求明确时直接完成不无谓反问
- [ ] 每个决策字段有 locator + 逐字 quote；quote 来自请求/附件/历史原文
- [ ] 主响应是完整可编辑交付件，不是提纲或写作建议
- [ ] 未确认/冲突/缺数据已写入 uncertainty/pending_human 与 limitations，无编造
- [ ] change_log 记录每次改动

完整清单（含逐项处置动作）见 `references/checklist.md`；自动校验用 `scripts/selftest.py`。

## 6. 降级策略

- 附件缺失/解析失败：该附件标 `[无法解析]`，相关 claim 标 `[待确认]`，不凭文件名补写。
- PDF/图片无法解析：用 pdftotext/渲染/OCR 尝试；失败计入 uncertainty。
- 请求歧义且无法唯一确定对象/动作：`clarification.needed=true`，`action=needs-clarification`，
  只提问。
- 版本未指定：`version_ref="未指定"`，并在 uncertainty 说明。
- 材料冲突：并列各方 + 来源，标 `[冲突待确认]`；取舍显式声明依据。
- 材料超长/格式不认识：按可用部分产出 `partial`，写入 limitations。
- 脚本失败：保留已落盘骨架，手工补字段，如实记录到 `errors`。
- 空输入/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py scan` | Step 0 输入发现 + 骨架落盘 |
| `scripts/main.py verify` | Step 3 动作/忠实/范围/澄清/版本/授权/证据七查 |
| `scripts/main.py report` | Step 4 合并报告回 result.json，自动回填并定 status |
| `scripts/main.py selfcheck` | 最小夹具自检（正常/空目录/坏 JSON），退出码 0 通过 |
| `scripts/selftest.py` | 自检入口（内部调 core_impl.selfcheck） |
| `scripts/core_impl.py` | 共享实现（被 main/selftest 复用） |

详见 `references/conventions.md`（schema 与动作分类）、`references/checklist.md`（清单与降级）。
