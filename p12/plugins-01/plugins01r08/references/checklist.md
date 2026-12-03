# 补全与核对清单（供 Agent 在阶段 2 使用）

本文不是题面复述，而是把"哪些结论需要填、证据怎么写、哪些坑不能踩"逐条列出。脚本已生成 `/app/work/analysis.json` 骨架和 `/app/work/evidence_candidates.json` 候选；Agent 只负责把语义字段从 `null` 补成真实结论，其余交给 `scripts/main.py render`。

## 1. analysis.json 字段与填写要求

| 字段 | 含义 | 填写要求 |
| --- | --- | --- |
| `analysis.research_context.summary` | 研究背景：在研究什么、对象是谁 | 1–4 句，只写材料里有的 |
| `analysis.research_context.evidence` | 背景结论的证据 | 每项 `{locator, quote}`，quote 逐字 |
| `analysis.current_workflow.steps` | 原做法的步骤 | 每步 `{id, name, pain, evidence}`；pain 写该步漏什么/错什么/费时什么 |
| `analysis.current_workflow.evidence` | 原做法的整体证据 | 同上 |
| `analysis.core_problem.statement` | 一句话核心困难 | 必须落到"漏证据/引入错误/费人工"之一 |
| `analysis.core_problem.evidence` | 核心困难的证据 | 逐字 |
| `analysis.improvement_rationale.statement` | 为什么改、为什么用插件/工作台 | 对照原做法写收益点 |
| `analysis.improvement_rationale.evidence` | 改进理由的证据 | 逐字 |
| `analysis.plugin_design.*` | 插件规格 | `name`/`trigger` 必填；`input_contract`/`output_contract` 写清楚；`steps` 是可复现操作；`verification` 写"结果如何回到原材料核对" |
| `analysis.actual_use` | 实际使用证据 | `present` 只能取 `true/false`；有证据才写 `true`，证据逐字；`missing` 列出还缺什么证据 |
| `analysis.uncertainty` | 不确定项 | 每项写"哪条结论、因何不确定、影响" |
| `analysis.limitations` | 限制 | 缺数据/缺软件/未验证处如实写 |
| `outputs` | 回填 `output_contract` 各字段的值 | 键名与契约完全一致；不知道就保持 `null`，不要猜 |

## 2. 证据三条铁律

1. **逐字**：`quote` 必须是材料里的原句，允许截断但必须加 `…`，不允许改写、概括。
2. **可定位**：`locator` 用 `文件名#L行号`（文本）或 `文件名#/json/路径`（JSON）；证据候选已带 locator，直接引用。
3. **冲突不藏**：同一指标两个来源不一致，两个都记，并在 `uncertainty` 标 `source_conflict`，不自作主张取一个。

没有证据时写 `not_reported`（放进 `summary`）或把该项留在 `null`，并补一条 `uncertainty`；禁止脑补数值、引用、DOI、运行记录。

## 3. 评分维度 → 必查项

| 评分维度 | 分值 | 必查项 | 对应产物 |
| --- | --- | --- | --- |
| 真实困难 | 15 | 背景+原做法+卡点齐全且带证据 | workflow_analysis.md |
| 开发理由 | 15 | 说明哪一步值得改、形式为何合适 | workflow_analysis.md / plugin_design.md |
| 新增能力 | 15 | 插件有 trigger/输入/步骤/输出，DSH 可装可跑 | plugin_design.md |
| 结果可靠 | 15 | 每条结论有 locator+quote；换材料脚本仍跑通 | evidence_map.json |
| 实际使用 | 20 | `actual_use.present=true` 且证据逐字；否则不得 `ok` | plugin_design.md |
| 实际改善 | 20 | 质量/错误/工作量变化有可核对依据，计入复核成本 | plugin_design.md / uncertainty |

## 4. 高频扣分点

- 把 `status` 写成 `ok` 却没有实际使用证据 → 直接失"真实使用"分。无证据时保持 `partial`，并写清缺什么。
- 只贴脚本产物的结构，不核对 quote 是否逐字 → "结果可靠"失分。
- 用泛泛的"提高效率/减少错误"代替具体可核对的改善 → "实际改善"失分。
- 修改了 `output_contract` 键名或漏掉未知键 → 结果契约失分。

## 5. 换一份材料能否跑通（通用性自测）

用一份**不含本案例字段**的陌生材料（例如只给一个 `notes.md`）跑 `scripts/main.py run`，检查：脚本不报错、`result.json` 合法、`status` 诚实（材料少时为 `partial`/`insufficient_evidence`）。这一步通过，"换一份适用材料仍能完成任务"才成立。
