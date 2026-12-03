# 评分维度 → 产物字段映射与证据溯源规范

本题 challenge.json 为 `human_review_only`（无 `output_contract`、无自动评分），满分 100 分。本 Skill 的产物必须能支撑评委按下表核对，而不是伪造分数。

## 1. 评分维度与可核对产物

| 维度 | 分值 | 评委依据 | Skill 应落盘的字段/产物 |
| --- | --- | --- | --- |
| 科研问题与插件价值·真实困难 | 15 | 原始材料说明共同研究什么、配合在哪一步出问题、有何影响 | `sources`（原始材料清单）、`title`、`summary`、`task_type` |
| 科研问题与插件价值·开发理由 | 15 | 结合原有共享工具/脚本/Skill，说明哪项操作值得接入 DSH | `summary`、`limitations`（注明复用了什么、改进什么） |
| 解决问题·新增能力 | 15 | 一方留下的材料/证据/方法，另一方接着使用、核对或补充 | `contributions`（各成员贡献与交接）、`artifacts`（共同产物） |
| 解决问题·结果可靠 | 15 | 共同产物与贡献可核对，换材料/修订仍能走通 | `evidence_map`（locator+quote+verified）、`change_log`、`decisions` |
| 真实使用·实际使用 | 20 | 至少一位实际合作者留下产物/批注/修订记录 | `contributions`、`evidence_map`（指向合作者批注/修订的逐字片段） |
| 真实使用·实际改善 | 20 | 对照原流程，核实减少追问/返工/错用，且计入成本后收益成立 | `summary`、`uncertainty`、`limitations`（诚实核算成本与收益） |

注意：若协作全由作者模拟，`真实使用与科研收益` 判 0 分。本 Skill **不得**替用户编造"实际合作者已使用"的证据；缺失时在 `limitations`/`pending_human` 中如实声明，交给人补齐。

## 2. 证据溯源硬性要求

- 每个关键结论、数值、分歧、贡献，必须能指回原始材料中的**逐字片段**：`evidence_map` 每项含 `locator`（文件路径，可带 `#` 片段或 `:行号`）与 `quote`（原文逐字，非转述）。
- `reconcile.py --finalize` 会自动把 `quote` 在源文件中做空白归一化子串匹配，结果写入 `verified`。`verified=false` 表示 quote 未在 locator 指向的文件中找到，需回到原文修正，不能保留无依据结论。
- 冲突不隐藏：同一指标两处来源不一致时，同时记录并标 `source_conflict`（见 `reconciliation.json` 的 `generic.conflicts`）。
- 禁止编造 DOI、引用、数值、分数；缺失写 `not_reported` 或放入 `pending_human`。

## 3. status 语义（必须诚实）

| status | 含义 |
| --- | --- |
| `ok` | 有证据、有决策、产物完整，可复核 |
| `partial` | 已产出可读产物，但有分歧未决或部分证据缺失 |
| `insufficient_evidence` | 材料不足，无法形成结论（如空输入） |
| `input_error` | 输入无法解析或写盘失败，已降级并记录 |

## 4. 可编辑产物规范

- 文本类：`.md` / `.json` / `.csv`，UTF-8，非空。
- 图形类：可编辑 `SVG` + 真实 `PDF`（`%PDF-` 开头）；若环境无转换工具，保留 SVG 并在 `limitations` 说明。
- 办公文档：`.docx` / `.pptx` / `.xlsx`（ZIP，`PK` 开头）。
- 主产物路径以相对 `/app/output` 的路径写入 `artifacts[].path`，便于评委打开。
