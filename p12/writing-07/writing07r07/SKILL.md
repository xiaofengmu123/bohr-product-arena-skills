---
name: writing-boundary-switch
description: >
  在多轮科研写作对话中，逐轮识别本轮的动作、对象、版本与授权范围：起草/清稿按需介入，
  忠实翻译、原样摘录、概念解释按原意交付，只作判断则只给判断；对象或用途无法唯一确定时
  先澄清而非猜测。维护跨轮历史与版本注册表，每条决策以 locator + 逐字 quote 溯源到请求、
  历史或附件原文，产出可复核的 /app/output/result.json。适用于修稿答复与局部授权、忠实任务
  控制、双用途译稿与版本切换等"边界识别与任务切换"场景。本变体强化鲁棒性：空输入、坏 JSON、
  缺参数、超大文件均优雅降级不崩溃。
version: 1.0.0
---

# 科研写作｜边界识别与任务切换（writing-boundary-switch）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"逐轮边界识别的写作执行器"：每次动笔前先判定本轮的动作、对象、
版本与授权范围，再交付；上一轮的动作规则不得带入新一轮。

- **何时使用**：当 `/input/case.json` 的任务属于多轮科研写作的"任务切换 / 局部授权 / 忠实
  任务控制 / 双用途译稿与版本切换"，且逐轮交付真实主响应时触发。
- **不使用**：纯文献检索、无材料凭空写作、仅问答、与写作边界识别无关的通用任务。
- **相对基础 Agent 的增益**：动作-对象-版本-范围五元组判定、澄清门、跨轮历史与版本注册表、
  逐条证据溯源（locator + 逐字 quote）、鲁棒降级（不崩溃、不编造）、可复核 result.json。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、材料清单与约束）与 `/input/task.md`
  （题目与评分/运行约定）；材料可能在 `/input/` 或 `/input/materials/` 子目录。
- 附件类型多样（txt/json/md/docx 等）：文本用 `utf-8-sig` 容错读取，JSON 用标准库解析，
  docx/xlsx 用可用工具解析；**不依据文件名或领域标签补造内容**。
- 中间产物写 `/app/work/`；最终产物与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径
  `scripts/main.py` 调用，路径以命令行参数传入。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层键 = `case_id` + `output_contract` 全部字段 +
固定附加字段（schema 见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省用文件名；
- output_contract 字段：以 case.json 的 `output_contract` 为准；未定义时默认
  `deliverable`、`decision_trace`、`version_limits`；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际完成度一致；
- `deliverable`：逐轮主响应（turn / request_id / action / clarification / response_path / response_quote）；
- `decision_trace`：逐轮五元组（action / object / version / scope / clarification）+ evidence；
- `version_limits`：对象 → 版本/来源文件的注册表；
- `sources`：材料条目与每条决策证据（locator + 逐字 quote）；
- `uncertainty` / `pending_human`：无法确认、冲突、缺失、需人工确认项；
- `change_log`：每次改动的 ts/step/note（确定性，不依赖墙钟）。

**每轮决策必须可溯源**：每条决策的 action/object/version/scope 判断都要附
`evidence`，其中 `locator` 指向请求/历史/附件（如 `requests.json#T01`、`source.txt#p2`），
`quote` 为该处逐字原文；澄清轮必须给出非空澄清问题。

## 4. 执行流程（预算 900 秒 / 64 次模型请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内必须先落盘 result.json 骨架与材料索引，之后只做增量改进；任何阶段
不得编造数据、不得猜测对象或动作。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读取 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`
  产出 `/app/work/material_index.json`、`contract_meta.json`、`session_state.json`、
  `/app/output/result.json`（status=partial，deliverable 未产出）。空输入自动降级
  `insufficient_evidence`，坏 JSON 降级 `input_error`，均不崩溃。

- **Step 1 材料索引与证据抽取**（3–12 分钟，约 8–14 次请求）
  逐材料读取并抽取请求序列、附件、历史与版本线索，写回 `material_index.json` 的
  `segments`（每条含 locator + 逐字 quote）与 `seeded_versions`；记录 `conflicts` 与
  `gaps`。quote 必须是材料原文字串，取不到标 `[无法解析]`。可重复执行
  `python3 scripts/main.py index --input /input --work /app/work`。

- **Step 2 逐轮决策与交付**（12–40 分钟，约 25–35 次请求）
  对每一轮请求按 5 节决策程序产出**真实主响应**（翻译稿 / 清稿 / 判断 / 澄清问题等），
  并把该轮五元组与证据落盘。跨 shell 推荐先把 decision 写入文件再
  `python3 scripts/main.py record --work /app/work --decision-file /app/work/decision_T01.json`
  （JSON 字段见 conventions.md；同轮重复 record 幂等）。在 bash 下也可直接
  `--decision '<json>'` 内联传入。

- **Step 3 一致性复核**（40–48 分钟，约 6–10 次请求）
  执行 `python3 scripts/main.py check --work /app/work --result /app/output/result.json`
  核对：决策五元组齐备、每条 evidence 有 locator+quote、澄清轮有非空问题、result.json
  可解析、轮数齐整。按报告修正缺项/悬空定位。

- **Step 4 收口**（48–55 分钟，约 4–8 次请求）
  执行 `python3 scripts/main.py merge --result /app/output/result.json --work /app/work`
  把逐轮决策、证据、版本注册表合并回 result.json，自动回填 sources/uncertainty/
  pending_human/version_limits（状态仅当无悬空、无缺项、轮数齐、有交付时提升为 complete）；
  再手工补 pending_human，留 5–10 分钟余量。最终执行
  `python3 scripts/selftest.py` 或 `python3 scripts/main.py selfcheck`，通过后交付。

## 5. 逐轮决策程序（本 Skill 的核心）

每轮按以下顺序执行，并把每个判断写入 evidence：

1. **取本轮请求逐字原文**：先复制本轮用户请求全文，作为 action 判定的首要证据。
2. **列本轮附件清单**：确定可用对象与版本；区分"新附件"与"沿用旧对象"。
3. **读历史决策**：读 `/app/work/session_state.json`，确认上一轮做了什么，但**不继承
   上一轮动作**；历史只用于判断对象/版本是否沿用。
4. **判定动作 action**（可多值）：
   `draft` 起草 / `clean` 清稿改写（删无据退让、收紧防御性表达）/
   `translate_faithful` 忠实翻译 / `excerpt_verbatim` 原样摘录 / `explain` 概念解释 /
   `judge` 只作判断 / `mixed` 复合逐项判定 / `clarify` 澄清。
   规则：忠实任务（translate_faithful / excerpt_verbatim）**不介入清理**，保留全部内容、
   否定句、判断与限制；judge 只给判断不改文本；mixed 逐项判定，不用单一开关。
5. **判定对象 object 与版本 version**：对象/版本必须来自**本轮 request + attachment**；
   引用材料里的"建议/意见"不是用户授权，只有用户明确指令才授权修改。
6. **判定范围 scope**：whole / 指定句 / 指定段 / 局部行；只处理获准部分。
7. **澄清门**：对象、动作或用途确实无法唯一确定时，先给出澄清问题（本轮主响应就是问题），
   不猜测交付；要求明确时直接完成。
8. **执行并记录**：产出主响应 + `record` 落盘五元组与 evidence。

## 6. 自检清单（逐条对应评分维度，详见 references/checklist.md）

- [ ] result.json 含 case_id + output_contract 全字段 + status/sources/uncertainty/pending_human/change_log
- [ ] 每轮主响应是真实交付物（译文/清稿/判断/澄清），不是动作标签或过程说明
- [ ] 每轮 decision_trace 五元组齐备；action 与请求一致，忠实任务未误清稿，清稿任务未原样照抄
- [ ] object/version/scope 来自本轮请求+附件；引用材料中的建议未被当作授权；范围未越界
- [ ] 每条 evidence 有 locator + 逐字 quote；澄清轮有非空问题；无悬空定位
- [ ] 版本注册表与跨轮历史一致；对象切换已体现（如 source.txt → editor-source-v2.json）
- [ ] change_log 留痕（init/index/record/check/merge）；status 与实际完成度一致，不虚标 complete
- [ ] 未确认/冲突/缺材料已如实写入 uncertainty/pending_human 与 limitations，无编造

## 7. 降级策略（缺数据/缺软件/超限，绝不编造）

- 空输入/坏 JSON/坏编码：脚本不崩溃，写合法 result.json（`insufficient_evidence`/`input_error`）。
- 缺解析工具（docx/OCR）：用可用工具；失败标 `[无法解析]`，不凭文件名/标签补写。
- 超大文件：单文件 >2MB 跳过并写入 `degradations`，用可读部分产出 partial。
- 缺参数/未知参数：`--input/--output/--work` 缺省指向 `/input`、`/app/output`、`/app/work`。
- 材料冲突/用途不明：并列各方+来源，标 `[冲突待确认]`；需取舍时显式声明依据；无法确定先澄清。
- 脚本运行失败：保留已落盘骨架，手工补字段，如实记录失败原因到 `errors`。
- 重复运行：同输入结果确定性一致（固定 key 排序、幂等 record、change_log 用步号不用墙钟）。

## 8. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step 0 骨架落盘（result.json + 材料索引 + 会话状态） |
| `scripts/main.py index` | 重建材料索引（文本段落 / JSON 叶子 → locator+quote） |
| `scripts/main.py record` | 记录一轮决策（幂等，更新版本注册表） |
| `scripts/main.py check` | 一致性检查（五元组 + 证据 + 轮数 + result 可读性） |
| `scripts/main.py merge` | 合并决策/证据到 result.json，自动回填并提升状态 |
| `scripts/main.py selfcheck` | 最小夹具自检，退出码 0 为通过 |

schema 见 `references/conventions.md`，清单与降级处置见 `references/checklist.md`。
