# 评分维度对照与复核清单

本文件把题目评分表映射到 result.json 字段，供运行时逐步回填与交付前复核。任何一条结论都必须能从 `/input` 的材料中定位到逐字片段。

## 一、科研问题与插件价值（30 分）

- **真实困难（15）**：材料能说明「研究什么、原做法卡在哪里、对后续研究有何影响」。
  - 回填：`problem_and_value.real_difficulty.claim` + `evidence`（≥1 条 locator+quote）。
  - 复核：能否一句话说清卡点？卡点是证据里的具体步骤，不是泛泛的「效率低」。
- **开发理由（15）**：结合原做法说明哪一步值得改进、所选形式（Skill/Agent/工作台）为何合适。
  - 回填：`problem_and_value.development_rationale.claim` + `evidence`。
  - 复核：是否写明了「原做法 → 改进点 → 形式选择依据」三段。

## 二、插件解决问题的能力（30 分）

- **新增能力（15）**：插件在 DSH 中能完成的**具体科研操作**，可被核对。
  - 回填：`solution_capability.new_capability`，写明输入、步骤、产物。
  - 复核：把能力描述读给一个不了解本课题的人，能否照做并复现。
- **结果可靠（15）**：结果能回到原材料或独立参照核对，换一份适用材料仍可用。
  - 回填：`solution_capability.result_reliability` + `verification`（逐条验证方法）。
  - 复核：每条数值/结论都有 `sources` 回指；冲突信息是否标 `source_conflict`。

## 三、真实使用与科研收益（40 分）

- **实际使用（20）**：材料能说明产物已用于本人哪一步研究。
  - 回填：`real_usage.actual_usage`；**只写材料中出现的用法**。
  - 复核：若无实际使用证据 → `status=insufficient_evidence`，不编造，`pending_human` 列缺口。
- **实际改善（20）**：相比原做法，能核实质量/错误/工作量变化，且计入准备与复核成本后仍成立。
  - 回填：`real_usage.actual_improvement` + `evidence`。
  - 复核：是否给出「改进前 vs 改进后」的可比指标，并扣除插件开发/复核成本。

## 四、交付要求（三样，与题目一致）

- 插件文件 → `deliverables.plugin_files`（列出真实路径）。
- 样例与实际产物 → `deliverables.sample`。
- 使用说明 README → `deliverables.readme` + `/app/output/readme.md`。

## 五、通用复核（每次交付前跑一遍）

1. `python3 -B scripts/main.py --finalize --output /app/output` 退出码 0。
2. result.json 可 `json.load` 解析；`case_id` 非空；`status` 在合法取值内。
3. 所有关键结论都在 `sources` 中，且 quote 与 locator 是原文逐字片段。
4. `uncertainty`/`limitations`/`pending_human` 非空是允许的，且每条都有原因；不是掩盖而是诚实。
5. 空输入、坏 JSON、缺文件三种情况退出码 0 且写合法 result.json（由 `main.py` 保证）。
