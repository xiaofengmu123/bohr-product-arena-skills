---
name: research-evidence-workbench
description: 把研究材料（论文、笔记、史料、访谈、数据表）处理成可复核的证据化摘要与数值事实表：确定性抽取数值/单位/DOI/引用/年份，每条事实保留逐字 quote 与 locator，写作时可直接回原文核对。用于搜读文献、整理史料或访谈、实验分析等容易漏证据、引错数值、大量翻原文的环节。当需要把某类科研材料沉淀为可核对的结构化产物时使用。
version: 1.0.0
---

# 科研证据工作台

## 1. 角色与何时使用

本 Skill 把"从研究材料里取一个数值、核对一处出处"这类容易出错又费人工的步骤自动化。Agent 负责：①确定性抽取可核验事实；②通读材料写出带证据锚点的可读综合。适用信号：需要比较多篇论文数值、整理访谈/史料、核对实验数据出处、写作时反复回原文找数字。不适用：需要训练模型、联网生成新知识、或输入里根本没有可核验文本的纯聊天。

## 2. 输入契约（运行时真实路径）

- 输入目录 `/input/`：`task.md`（题目/指令，必读）+ `case.json`（案例材料与可选 `output_contract`）+ 任意 `materials/` 或文本文件。
- 不假设固定键名：脚本会扫描 `/input` 全树，识别 `.md/.txt/.csv/.json/...`；`case.json` 里的 `content/text/abstract/materials/notes/data/transcript` 字段同样当作证据源。
- 缺省参数：`--input /input --output /app/output --work /app/work`；单文件 > 2 MB 跳过并记录。

## 3. 输出契约（全部写进 `/app/output/`）

- 必需主产物 `/app/output/result.json`，字段：
  - `case_id`、`status`（`ok | partial | insufficient_evidence | input_error`）；
  - 题目 `output_contract` 的**全部字段原样回填**（缺失给 `null`/`[]`，不改名、不删未知键；题目未提供时用默认契约，见 `references/evidence_rules.md`）；
  - 附加 `sources`（每份材料：路径/角色/字节数/事实数）、`uncertainty`、`change_log`、`runtime`、`errors`、`degradations`、`pending_human`。
- 辅助产物：`analysis.md`（可编辑的 Markdown 综合+事实表）、`evidence_map.json`（每条事实 `{kind,value,unit,quote,locator}`）。
- 证据硬要求：每条关键结论/数值必须能回到 `quote`+`locator`；冲突两来源都记录并标 `source_conflict`；缺失写 `not_reported`/`pending_human`，**绝不编造数值、DOI、URL**。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

| 阶段 | 时间 | 请求预算 | 动作 | 输入 → 输出 |
| --- | --- | --- | --- | --- |
| 0. 定位 | 0–30 s | 1–2 | 确认 skill 根目录，`ls /input`、读 `task.md` | 输入清单 |
| 1. 落骨架 | 30–150 s | 2–4 | `python3 -B scripts/main.py`：先写合法 partial 骨架，再抽取事实 | `/input → /app/output/result.json`(骨架)+`evidence_map.json` |
| 2. 通读综合 | 150–600 s | 20–40 | 模型通读材料，在 `analysis.md` 写带 `(locator)` 锚点的综合结论 | 材料 → `analysis.md` |
| 3. 合并终态 | 600–780 s | 3–5 | `python3 -B scripts/main.py --mode finalize`：把模型结论并入 result | `analysis.md → result.json` |
| 4. 自检修正 | 780–900 s | 2–8 | 按 `references/checklist.md` 逐条核验并修错 | 终版产物 |

硬要求：**前 3 分钟（180 s）内必须已落盘一版 `result.json`**，之后只做增量改进，禁止推倒重来。每阶段结束若还有预算就继续下一步，预算耗尽以当前 `result.json` 为最终产物。

## 5. 自检清单（对应评分维度，交付前逐条勾选）

见 `references/checklist.md`，核心五组：A 科研问题与价值（真实困难/开发理由）；B 解决问题能力（换材料能跑、证据可回溯、产物可打开、冲突不隐藏）；C 真实使用与收益（有样例、复核成本低、收益可量化）；D 健壮性（空目录/坏 JSON/缺参数/重复运行四测）；E 格式契约（字段齐全、骨架先行、文件数与体积上限）。

## 6. 降级策略（缺数据/缺软件时如实标注，不编造）

- 编码坏：`utf-8-sig → utf-8 → gb18030 → latin-1 → errors="replace"`，记入 `degradations`。
- 空输入/无事实：`status=insufficient_evidence`，在 `uncertainty` 列出缺口，不填充示例。
- 模型不可用：用确定性摘要兜底，`analysis.md` 标注"未做推断式综合"。
- 中途异常：已有骨架兜底，`errors` 记录，进程退出码非 0 也保证有合法 `result.json`。
- 缺第三方库：脚本只用标准库，无需安装；若平台禁止写盘，降级到最小合法结果并说明。

## 7. 脚本与参考索引

- `scripts/main.py`：入口，参数见 `--help`；相对路径调用（在 skill 根目录执行）：
  - `python3 -B scripts/main.py`
  - `python3 -B scripts/main.py --mode finalize`
- `scripts/extract.py`：被 main 引用的确定性抽取器，不单独调用。
- `references/evidence_rules.md`：证据规则、状态定义、默认 output_contract。
- `references/checklist.md`：交付前逐条勾选的自检清单。
