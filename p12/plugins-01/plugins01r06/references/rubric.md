# 评分维度 → 产物映射与交付检查（references）

本题满分 100，人工评审。下表把评分维度落到具体产物，Agent 在自检时逐项核对。

## 1. 科研问题与插件价值（30）

| 依据 | 产物落点 |
|---|---|
| 真实困难（15） | `draft.md` 开头"原做法卡在哪一步"：引用需翻原文、易抄错单位/出处、人工耗时 |
| 开发理由（15） | `draft.md` 说明"为什么用证据表+逐字引文"能解决该困难 |

- 检查：初稿是否点明具体困难，而不是空泛说"提高效率"。

## 2. 插件解决问题的能力（30）

| 依据 | 产物落点 |
|---|---|
| 新增能力（15） | `evidence_table.csv` + `evidence_map.json`：可核对的事实表，是现有工具没有的结构化产物 |
| 结果可靠（15） | 每个关键数值有 `locator + quote`；换一份材料仍能抽取；冲突被记录 |

- 检查：抽样 3 个数值，核对 `quote` 是否与原文逐字一致；`source_conflicts` 是否非空但未删除。

## 3. 真实使用与科研收益（40）

| 依据 | 产物落点 |
|---|---|
| 实际使用（20） | `draft.md` 或 `result.json` 说明产物已用于哪一步研究（如综述某章节） |
| 实际改善（20） | 说明与原做法相比：核对工作量减少、抄错减少，且计入复核成本后仍成立 |

- 检查：若只有演示、没有本人实际使用的说明，本维度不得分——`result.json` 里 `limitations` 应如实写"未提供实际使用证据"。

## 4. 交付检查（提交前逐条过）

- [ ] `SKILL.md` 含 name/description/version 的 YAML frontmatter。
- [ ] 脚本只用标准库，路径为相对路径 `scripts/*.py`。
- [ ] `python3 -B scripts/main.py --help` 与 `python3 -B scripts/finalize.py --help` 退出码 0。
- [ ] 空输入、坏 JSON、缺输入三种情形各跑一次，均退出码 0 且 `result.json` 合法。
- [ ] `result.json` 含 `case_id`、`status`、`output_contract` 全部键、`sources`、`uncertainty`、`change_log`。
- [ ] 不预写正式测试产物、不复制题面、不伪造评测分数。
