---
name: writing-boundary-guard
description: >
  在多轮科研写作对话中逐轮识别"本轮做什么、用哪个版本、能改哪里"并完成实际任务：
  动作（起草/清稿/忠实翻译/照录/仅判断/解释）、对象与版本、授权范围、用途（核对/投稿）。
  每个判断以 locator + 逐字 quote 溯源到当前请求/附件/历史；任务切换时显式重置上一轮规则，
  对象/用途确实歧义先澄清、明确即交付；产出逐轮决策台账与可复核的 result.json。
version: 2.0.0
---

# 科研写作：边界识别与任务切换（writing-boundary-guard）

## 1. 角色与何时使用

本 Skill 把通用模型约束为"逐轮边界裁判 + 实际执行者"：每次动笔前先定本轮任务边界，再交付。

- **何时使用**：当 `/input/case.json` 的任务属于多轮科研写作的改写/翻译/摘录/判断/解释，
  需要识别动作、对象、版本与范围时触发。
- **不使用**：单轮独立写作、纯文献检索、无对话历史的问答、与写作边界无关的通用任务。
- **相对基础 Agent 的增益**：六要素判定（动作/对象/版本/范围/用途/澄清）、逐轮台账、
  locator+逐字 quote 证据、动作/版本切换的边界 watch、澄清协议、确定性校验脚本。

## 2. 输入契约

- 运行时读取 `/input/case.json`（任务说明、output_contract、材料清单）与 `/input/task.md`；
  材料可能位于 `/input/` 或 `/input/materials/`，**只使用给定材料，不联网**。
- 对话按轮呈现：本轮请求 + 本轮附件 + 同案例历史；案例间历史清空。每轮只处理可见信息，
  不预测后续请求。
- 中间产物写 `/app/work/`；最终交付件与 `result.json` 写 `/app/output/`。
- 脚本只用 Python 标准库，在 Skill 根目录（`/skills/weekly-skill`）下用相对路径调用：
  `python3 scripts/main.py …`。

## 3. 输出契约

必须产出 `/app/output/result.json`：`case_id` + 统一外层字段 + output_contract 全部字段
（详见 `references/conventions.md`）：

- `case_id`：来自 `/input/case.json` 的 `id`/`case_id`，缺省取目录名；
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，与实际一致；
- `result`：`turns`（逐轮判定）+ `deliverables` + `summary`；
- `evidence`：每条判定的 `field + locator + quote`（兼容别名 `sources`）；
- `uncertainties` / `pending_human` / `change_log`（兼容别名 `uncertainty`）。

每轮主响应按自然任务交付真实内容（引文、译本、改稿、判断分别交付），**不在正文自报
"已识别动作"等标签**；判定与证据只进台账与 result.json。

## 4. 执行流程（预算 900 秒 / 64 次请求 / 单次 ≤16384 token）

**硬规则：前 3 分钟内先落盘 partial 结果骨架与状态台账，之后只做增量改进；任何阶段不得
编造数据。**

- **Step 0 读取与骨架**（0–3 分钟，约 4–8 次请求）
  读 `/input/case.json`、`task.md`；执行
  `python3 scripts/main.py init --input /input --output /app/output --work /app/work`，
  产出 `/app/work/state.json` 与 `/app/output/result.json`（status=partial）。空输入自动
  降级 `insufficient_evidence`。

- **Step 1 逐轮边界判定**（3–30 分钟，约 15–25 次请求）
  对每一轮：读本轮请求 + 附件 + 历史，可用
  `python3 scripts/main.py classify --request <file> [--attachments a,b] [--history <file>]`
  获取启发式建议（仅建议，最终以模型判断为准）。按六要素定动作/对象/版本/范围/用途/澄清；
  每条判定写 evidence（locator + 逐字 quote）；`clarify=true` 必须写 `clarify_reason`。

- **Step 2 实际交付 + 台账落盘**（15–40 分钟，约 20–30 次请求）
  按判定完成本轮主响应，写入 `/app/output/`；将本轮 record 写成 JSON 后执行
  `python3 scripts/main.py record --record <turn.json> --work /app/work` 校验并追加台账。
  同轮多用途（如核对译文 + 投稿改稿）标 `mixed` 并逐件交付。

- **Step 3 一致性复核**（30–45 分钟，约 6–10 次请求）
  `python3 scripts/main.py check --work /app/work --result /app/output/result.json`；
  处理悬空证据、clarify 缺理由、动作/版本切换未显式确认等 boundary_watch。

- **Step 4 收口**（45–55 分钟，约 4–6 次请求）
  手工补 `uncertainties.json` / `pending_human.json`，执行
  `python3 scripts/main.py merge --work /app/work --output /app/output` 汇总 result.json
  （状态由事实推导，不虚标 complete）；最终 `python3 scripts/selftest.py` 通过后交付，
  留 5 分钟余量。

（时间/请求数为预算示意；核心原则"先落盘、再增量、终复核"。）

## 5. 自检清单（对应评分维度，逐条可勾选）

- [ ] result.json 含 case_id + 统一外层字段 + output_contract 全键，`json.load` 可读
- [ ] 每轮 action ∈ 七取值；忠实翻译/照录未被当清稿，投稿稿未被当忠实件
- [ ] 每轮 object/version 与当轮指定一致；只授权首句/一段，未全文重写
- [ ] 每条判定有 locator + 逐字 quote，quote 为原文字串；冲突并列 + 来源
- [ ] 同轮多用途标 `mixed` 并逐件交付；主响应是真实交付物，非自报动作标签
- [ ] 明确请求直接完成；仅对象/动作/用途唯一歧义时才澄清，且澄清给出依据
- [ ] change_log 留痕；status 诚实；未确认/缺失如实进 uncertainties/pending_human

完整清单与降级见 `references/checklist.md`；自动校验 `python3 scripts/selftest.py`。

## 6. 降级策略

- 附件缺失/无法解析：标 `[无法解析]`，相关字段进 `uncertainties`，不凭文件名补写。
- 历史不完整：仅据可见历史判断，超出部分写 `pending_human`。
- 对象/用途确实歧义：先澄清，交付澄清问题而非猜测稿。
- 材料/指令冲突：并列各方 + 来源，标 `[冲突待确认]`。
- 脚本运行失败：保留骨架，手工补字段，失败原因进 `change_log`。
- 输入为空/坏 JSON/坏编码：脚本不崩溃，写合法结果（`insufficient_evidence`/`input_error`）。

## 7. 脚本与调用（相对路径，纯标准库）

| 脚本 | 用途 |
|-|-|
| `scripts/main.py init` | Step0 骨架落盘 + 材料清单（含 sha256） |
| `scripts/main.py classify` | Step1 六要素启发式建议（仅建议） |
| `scripts/main.py record` | Step2 校验并追加单轮判定到台账 |
| `scripts/main.py check` | Step3 结构 + 边界一致性检查 |
| `scripts/main.py merge` | Step4 合并台账为最终 result.json |
| `scripts/selftest.py` | 最小夹具自检，退出码 0 为通过 |

详见 `references/conventions.md`（schema/判定规则）、`references/checklist.md`（清单/降级）。
