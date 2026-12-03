---
name: sci-evidence-workbench
description: >-
  科研材料证据化工作台：把论文、笔记、表格、史料等零散材料整理成可回溯源头的证据表与结构化笔记，
  每条结论/数值带 locator、逐字 quote、单位与置信度，冲突与缺口显式标注；用于文献比较、史料整理、
  实验记录汇总等"引用即核对"的科研环节。
version: 1.0.0
---

# 科研材料证据化工作台（sci-evidence-workbench）

## 1. 角色与使用时机

本 Skill 让 Agent 承担一项具体科研操作：**把研究者手头的原始材料整理成"每一条结论都能回到原文"的证据化产物**。
当一个科研任务需要比较多篇文献的数值、汇总史料/访谈、梳理实验记录，且"引用时总得回头翻原文、容易漏证据或抄错数"时使用。

不适合：纯聊天问答；只需一次性运行的临时脚本；材料本身已是结构化、无需溯源核对的数据。

## 2. 输入契约

运行时输入固定为：

- `/input/case.json`：案例元信息，可能含 `output_contract`（输出字段清单）。
- `/input/task.md`：题目说明与评分维度。
- `/input/` 下其他材料（`materials/`、`*.md`、`*.txt`、`*.json`、`*.csv`、`*.pdf` 等）均可作为证据来源。

产物写往：

- `/app/output/`：最终产物，含 `result.json` 与主产物文件。
- `/app/work/`：中间文件（材料清单等），不对外交付。

**先运行 `python3 scripts/main.py init` 自动发现材料并回填输出字段**，不要自行假设固定文件名或键名。

## 3. 输出契约

必须产出 `/app/output/result.json`，结构如下：

- `case_id`：从 case.json/task.md 提取；缺失写 `"unknown"` 并在 `errors` 注明。
- 题目 `output_contract` 的**全部字段原样回填**：缺值给 `null`/`[]`/`{}`，不改名、不删未知键。若 case.json 无 `output_contract`，按默认契约回填：`summary`、`analysis`、`evidence_table`、`artifacts`、`evidence_map`。
- 固定附加键：`status`（`ok | partial | insufficient_evidence | input_error`）、`sources`、`uncertainty`、`change_log`。
- 建议附加键：`pending_human`、`errors`、`degradations`、`runtime`。

主产物（文本类）写成可打开、可编辑、可复现的 `.md` + `.json`：`analysis.md`（结构化笔记）与 `evidence_map.json`（证据映射，每项含 `locator` 与逐字 `quote`）。每一条关键结论/数值/图元都要能指回材料中的逐字片段。

## 4. 执行流程（总预算 900 秒 / ≤64 次模型请求）

时间预算为上限，宁早勿晚；**前 3 分钟必须先落盘一版 result 骨架，之后只做增量改进**。

1. **初始化（≤3 分钟，≈2 次请求）**
   输入 `/input/`。执行 `python3 scripts/main.py init`；读材料清单。
   输出 `/app/output/result.json`（`status="in_progress"` 的合法骨架）、`/app/work/materials.json`。
   此步失败则降级：手写最小骨架，保证 result.json 仍合法存在。

2. **通读材料（3–6 分钟，≈8 次请求）**
   输入材料清单。逐篇读入（单文件 >2MB 跳过并记入 `degradations`）。
   输出草拟 `sources` 列表（文件名 + 可定位节段）。

3. **抽取与制表（6–11 分钟，≈30 次请求）**
   输入已读材料。抽取关键结论/数值/事实，每条附 `locator` + 逐字 `quote` + 单位 + 置信度。
   输出 `evidence_map.json`、`analysis.md`、`evidence_table`（contract 字段）；冲突标 `source_conflict`，缺口标 `not_reported`/`pending_human`。

4. **回填与收尾（11–14 分钟，≈15 次请求）**
   输入 evidence_map 与 analysis。把 contract 字段写回 result.json，设 `status`，写 `uncertainty`、`change_log`。
   执行 `python3 scripts/main.py finalize` 规范化落盘。

5. **自检与修整（14–15 分钟，≈9 次请求）**
   执行 `python3 scripts/check.py`；逐条核对第 5 节；发现问题回第 3/4 步修正。
   输出 `/app/output/result.json` 最终版 + 主产物。

任何一步超时：立即 `finalize` 当前已填内容，`status` 如实降为 `partial` 或 `insufficient_evidence`。

## 5. 自检清单（对应评分维度）

- [ ] 真实困难：`analysis`/`change_log` 写清原做法卡在哪一步、会漏掉什么证据。（科研问题·真实困难 15）
- [ ] 开发理由：写明"逐条带 quote 的证据表"为何能解决这一步，而非纯聊天。（科研问题·开发理由 15）
- [ ] 新增能力：`analysis.md` + `evidence_map.json` 是真实处理材料得到、可复现运行。（解决问题·新增能力 15）
- [ ] 结果可靠：每条结论/数值都能用 `locator`+`quote` 回到原文；冲突未隐藏。（解决问题·结果可靠 15）
- [ ] 实际使用：产物记录在本研究哪一步使用（`analysis.md` 的"使用位置"段）。（科研收益·实际使用 20）
- [ ] 实际改善：写明省下多少翻查/核对成本、避免哪些错误，计入准备成本后仍成立。（科研收益·实际改善 20）
- [ ] 契约完整：`check.py` 全 PASS；result.json 含 case_id + contract 全字段 + status/sources/uncertainty/change_log。
- [ ] 未编造：无伪造数值/引用/DOI；缺失处如实标 `pending_human`/`not_reported`。

## 6. 降级策略

- **缺材料/材料不足**：`status="insufficient_evidence"`，`analysis` 写清缺口，绝不编造章节或数值。
- **坏 JSON/坏编码**：脚本容错读取并记入 `errors`/`degradations`，继续处理其余材料。
- **缺依赖**：脚本只用 Python 标准库；`python3` 不可用时改 `python`，仍失败则 result.json 记 `input_error`。
- **写盘失败**：降级为最小合法 result.json，进程不得崩溃。
- **超时/超请求**：立即 finalize 已有内容，`status` 降为 `partial`，在 `uncertainty` 注明未完成部分。
