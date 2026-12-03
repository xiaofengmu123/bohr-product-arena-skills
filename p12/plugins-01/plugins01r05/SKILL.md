---
name: research-workflow-plugin-designer
description: 读取科研原始材料（课题说明、史料/访谈、实验数据、论文等），定位一个"现有工具会漏证据、出错或费人工"的具体环节，设计可重复调用的 DSH 插件（Skill/Agent/科研工作台）并产出可复核的证据映射与 result.json。当任务要求"改进自己的科研工作流程并沉淀为插件"时使用。
version: 1.0.0
---

# 科研工作流程插件设计器

## 1. 角色与使用时机

本 Skill 把「从科研环节里找出痛点 → 设计可复用插件 → 用证据说明价值与可靠性」这条流程固定下来，供 DeepSeek Harness（DSH）在固定案例上重复执行。

**何时使用**：任务要求基于研究材料改进科研工作流、产出插件设计（Skill / Agent / 科研工作台）时。**不适用**：一次性脚本、与证据无关的纯聊天、没有科研材料却要求虚构结果的场景。

**核心承诺**：输入可解析、输出可复核、失败可解释、重复运行结果一致；没有真实材料就如实报 `insufficient_evidence`，绝不编造数值、引用或「实际使用」证据。

## 2. 输入契约（运行时）

- 原始输入目录 `/input/`，至少含 `case.json` 与 `task.md`；可能还有 `materials/`、`notes.md`、`data/` 等。
- 不假设固定文件名：用 `scripts/main.py --inventory` 扫描并清点全部输入。
- 文本一律按 `utf-8-sig` 容错读取（处理 BOM、坏编码、坏 JSON）；单文件 > 2MB 跳过并记入 `degradations`。
- `case.json` 若含 `output_contract`，其全部键必须原样回填到 result.json；缺值给 `null`/`[]`，不改名、不删未知键。
- 产物统一写入 `/app/output/`，工作目录 `/app/work/`（均为绝对路径）。

## 3. 输出契约（必须产出）

`/app/output/result.json`，字段如下；`case_id` 优先取 case.json 的 `id`/`challenge_id`，缺失则回退为 `case`。

| 键 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 案例标识 |
| `status` | string | `ok \| partial \| insufficient_evidence \| input_error`，须诚实 |
| `problem_and_value` | object | `real_difficulty`、`development_rationale`，各带 evidence 列表 |
| `solution_capability` | object | `new_capability`、`result_reliability`、`verification` |
| `real_usage` | object | `actual_usage`、`actual_improvement`、`evidence` |
| `deliverables` | object | `plugin_files`、`sample`、`readme` |
| `sources` | array | 每条 `{locator, quote, role}`，定位到原材料 |
| `uncertainty` | array | 每条 `{item, reason, mitigation}` |
| `change_log` | array | 每条 `{ts, action, reason}` |
| `limitations` / `degradations` / `pending_human` / `errors` | array | 诚实标注，不允许编造 |
| `runtime` | object | `started_at`、`finished_at`、`elapsed_s`、`model_requests` |

主产物除 result.json 外，建议另写 `plugin_proposal.md`（插件设计说明）与 `readme.md`（使用说明），保证「可打开、可编辑、可复现」。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。硬约束：**前 180 秒内必须落盘一版合法 result.json 骨架**，之后只做增量改进，任何中途异常都保留该骨架。

| 步骤 | 输入 | 输出 | 预算 |
|---|---|---|---|
| 0 初始化 | 空 | `/app/output/` 目录 + result.json 骨架（status=`partial`） | ≤60s / ≤4 请求 |
| 1 发现与清点 | `/input/` | 输入清单（`scripts/main.py --inventory`） | ≤60s / ≤4 请求 |
| 2 证据抽取 | 清单内文本 | evidence 片段（locator+quote，`scripts/evidence.py`） | ≤120s / ≤8 请求 |
| 3 定位痛点 | 证据片段 | `problem_and_value` 回填 | ≤180s / ≤10 请求 |
| 4 设计插件 | 痛点 + 材料 | `solution_capability` + `deliverables` | ≤180s / ≤12 请求 |
| 5 使用与收益 | 材料中的实际用法 | `real_usage` 回填 | ≤150s / ≤10 请求 |
| 6 校验与收尾 | result.json | `scripts/main.py --finalize` 校验字段；写 `plugin_proposal.md`/`readme.md` | ≤90s / ≤6 请求 |
| 7 兜底复查 | 全部产物 | 自检清单逐条勾选，修正 `limitations`/`uncertainty` | 剩余 / 余量 |

每一步先落盘、后分析；每完成一个维度立即用 `change_log` 记录，保证可回溯。

## 5. 自检清单（交付前逐条勾选）

- [ ] result.json 存在且是合法 JSON；含 `case_id` 与 `status`。
- [ ] 若 case.json 有 `output_contract`，其全部键原样回填，缺值给 `null`/`[]`。
- [ ] `problem_and_value.real_difficulty` 有 ≥1 条 `sources` 证据（locator + 逐字 quote）。
- [ ] `solution_capability.new_capability` 说明插件能完成的具体科研操作，可被核对。
- [ ] `real_usage` 中「实际使用」仅写材料中出现的用法；材料缺失时标 `insufficient_evidence`，不编造。
- [ ] 每条关键结论/数值都能回指 `sources`；冲突信息两方都记录并标 `source_conflict`。
- [ ] `uncertainty`/`limitations`/`pending_human` 如实填写；无引用、DOI、数值是凭空添加的。
- [ ] 重复运行同一输入，结果骨架与确定性部分一致。
- [ ] 空输入、坏 JSON、缺文件三种情况均退出码 0 且写合法 result.json。

## 6. 降级策略

- **缺材料/证据不足**：`status=insufficient_evidence`，在 `pending_human` 列出缺口；绝不用示例填充。
- **缺软件/依赖**：脚本只依赖标准库；若环境缺失 `python3`，则在 `errors` 记录并仍写入最小合法 result.json。
- **写盘失败**：降级到最小合法产物（case_id+status+errors），不让进程崩溃。
- **冲突与不确定**：写入 `uncertainty` 与 `sources` 的 `source_conflict`，不隐藏、不臆断。
