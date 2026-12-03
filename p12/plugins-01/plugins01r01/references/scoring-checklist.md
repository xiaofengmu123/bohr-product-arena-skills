# 评分维度对照与交付自检

评分满分 100，三个维度（权重来自题目评分表）。本文件给出每条的核对点，供交付前逐项勾选。

## 一、科研问题与插件价值（30）

- 真实困难（15）：材料能说明"研究什么、原做法卡在哪、对后续研究的影响"。核对点：`research_problem_value.claims.real_difficulty.claim` 有具体困难，且 `evidence` 指向材料中的原话。
- 开发理由（15）：说明"哪一步值得改进、所选形式为什么适合"。核对点：`development_rationale.claim` 解释为何用证据溯源流程，且不空泛。

## 二、插件解决问题的能力（30）

- 新增能力（15）：作品在 DSH 中完成具体科研操作，评委能核对"处理了什么、产出了什么"。核对点：`artifacts` 存在，`evidence_map.json` 与 `extracted_facts.md` 可打开。
- 结果可靠（15）：结果能回到原材料或独立参照核对，换一份材料仍能完成任务。核对点：每条 `evidence_map` 有 `locator`+`quote`；换材料重跑结果一致。

## 三、真实使用与科研收益（40）

- 实际使用（20）：有材料说明产物已用于哪一步研究。核对点：`real_use_benefit.claims.actual_use.claim` + 证据；材料未提供则标 `pending_human`。
- 实际改善（20）：与原做法相比，质量/错误/工作量有可核实的改善，且扣除准备成本后收益成立。核对点：`actual_improvement.claim` 给出对照；无对照则如实写 `pending_human`，不得补写。

## 交付前自检命令

```bash
python3 scripts/main.py --help                 # 退出码 0
python3 scripts/main.py --phase skeleton       # 骨架立即落盘
python3 scripts/main.py --phase all            # 完整执行
python3 scripts/main.py --selfcheck            # 打印 OK <status> <case_id>
```

三种边界情况各跑一次并确认退出码 0、`result.json` 合法：

1. 空输入目录 → `insufficient_evidence`
2. 坏 JSON/坏编码材料 → 记入 `errors`/`degradations`，其余材料继续处理
3. 输入目录不存在 → `input_error`

## 产物格式检查

- `result.json`：`json.load` 可解析；含 `case_id`、`status`、`sources`、`uncertainty`、`change_log` 与三个维度字段。
- `evidence_map.json`：JSON 合法，每条含 `locator`+`quote`。
- `extracted_facts.md`：Markdown 表格，行号与 `evidence_map` 一致。

## 红线

- 不编造评测分数、DOI、数值、实际使用证据。
- 材料不足时输出 `insufficient_evidence`/`pending_human`，不用示例填充。
- 脚本只用 Python 标准库，调用用相对路径 `scripts/main.py`。
