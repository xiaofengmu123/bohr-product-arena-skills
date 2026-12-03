---
name: sci-evidence-extractor
description: 把科研材料（文献段落、笔记、数据表、访谈记录）中的事实性论断抽取并逐字溯源，生成可复核的证据映射与比较表，用于综述写作、史料/访谈整理与实验分析的引证核对。当需要把某类科研材料沉淀成可复核、可复现的结构化产出，或担心数值引用漏掉单位与出处时使用。
version: 1.0.0
---

# sci-evidence-extractor

## 1. 角色与何时使用

本 Skill 解决科研写作与材料整理中的一个具体困难：Agent 能读几篇材料，但每次引用数值都要回原文翻找，容易漏掉**单位、出处、上下文**。本 Skill 把这一步沉淀为可复现流程——从任意科研材料中抽取含数值/单位的论断，逐条记录 locator 与逐字 quote，生成证据映射与比较表，写作时可直接回原处核对。

适用：文献综述的数值对比、史料/访谈的摘录归档、实验数据的出处整理、审稿核对。不适用：一次性问答、需要领域模型重训的任务、无材料可读时的内容生成。

## 2. 输入契约

运行时固定输入在 `/input/`，不假设文件名与键名，按"先发现、再假设"扫描：

- `/input/case.json`：案例元信息（可能含 `case_id`/`id`/`armiId`/`challenge_id`，容错读取）。
- `/input/task.md`：任务说明；`/input/materials/**`、`/input/*.md`、`/input/*.txt`、`/input/*.csv` 等为科研材料。
- 单文件上限 2MB，超限跳过并记入 `degradations`；文本按 `utf-8-sig`→`utf-8`→`gb18030`→`latin-1` 降级解码。
- PDF 在可用 `pdftotext` 时转文本，否则记为降级（见 §6），不得假装已解析。
- 所有产物写 `/app/output/`；临时/中间文件写 `/app/work/`。默认参数：`--input /input --output /app/output --work /app/work`。

## 3. 输出契约

必须产出 `/app/output/result.json`。本题 `challenge.json` 未提供显式 `output_contract`，按其评分表格构造契约：`case_id` + 三个评分维度字段 + 附加字段。

```json
{
  "schema_version": "1.0.0",
  "challenge_id": "challenge-cc48cba0",
  "case_id": "……",
  "status": "ok|partial|insufficient_evidence|input_error",
  "task_title": "……",
  "research_problem_value":   { "label": "……", "max_score": 30, "claims": { "real_difficulty": {"status":"……","claim":null,"evidence":[]}, "development_rationale": {"status":"……","claim":null,"evidence":[]} } },
  "problem_solving_ability":  { "label": "……", "max_score": 30, "claims": { "new_capability": {"status":"……","claim":null,"evidence":[]}, "result_reliability": {"status":"……","claim":null,"evidence":[]} } },
  "real_use_benefit":         { "label": "……", "max_score": 40, "claims": { "actual_use": {"status":"……","claim":null,"evidence":[]}, "actual_improvement": {"status":"……","claim":null,"evidence":[]} } },
  "sources": [], "uncertainty": [], "change_log": [],
  "artifacts": {}, "evidence_map": [], "pending_human": [], "errors": [], "degradations": [], "runtime": {}
}
```

硬性规则：

- `case_id` 与三个维度字段**必须原样保留、缺值给 `null`/`[]`**，不改名、不删未知键。
- 每个关键论断/数值的 `evidence` 引用 `evidence_map` 条目的 id，条目含 `source`、`locator`（如 `materials/paper.md#L12`）、逐字 `quote`。
- 冲突信息两条都记录并标 `source_conflict`；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。
- **严禁编造评测分数**：`max_score` 只是评分表的分值权重，不写入任何"得分"。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

| 步骤 | 输入 | 输出 | 时间/请求预算 |
| --- | --- | --- | --- |
| 1 落盘骨架 | `/input` | `result.json` 骨架（status 合法） | ≤30s，1 次脚本调用；**前 3 分钟内必须完成** |
| 2 发现与抽取 | 步骤 1 发现清单 | `evidence_map.json`、`extracted_facts.md` | ≤60s，脚本自动 |
| 3 补写维度论断 | 材料 + 证据映射 | 更新 `result.json` 三个维度 `claim`/`evidence` | ≤6min，≤40 请求 |
| 4 自检与降级 | 步骤 3 产物 | `python3 scripts/main.py --selfcheck` → `OK` | ≤1.5min，≤6 请求 |
| 5 收尾核对 | 全部产物 | 最终 `result.json` + 主产物 | 余量，≤4 请求 |

执行约定：

1. **先落盘再分析**：第 1 步用 `python3 scripts/main.py --phase skeleton` 立即写合法骨架；此后任何异常都不留残缺产物。
2. **只做增量改进**：第 2 步后不得重建骨架，只更新 `claim`/`evidence`、`change_log`、`uncertainty`。
3. 每步写一条 `change_log`（时间、step、detail、status）；`status` 诚实：材料不足即 `insufficient_evidence`。
4. 脚本调用一律用**相对路径**（见 §7）；不要重写脚本，改结果只改 JSON/Markdown。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] `result.json` 存在、JSON 合法，含 `case_id`/`status`/`sources`/`uncertainty`/`change_log` + 三个维度字段（能力 15）
- [ ] `evidence_map` 每条含 `locator` + 逐字 `quote`，可回原材料定位（结果可靠 15）
- [ ] 三个维度每条 `claim` 都有 `evidence` 支撑，无证据不写结论（价值 30）
- [ ] 无编造分数、DOI、数值；缺失标 `pending_human`（结果可靠 15）
- [ ] 空输入目录 → `insufficient_evidence`，退出码 0，不抛异常（健壮性）
- [ ] 同一输入两次运行，`evidence_map`/`artifacts`/`status` 一致（确定性：固定顺序、固定规则；`change_log`/`runtime` 时间戳除外）
- [ ] 换一份适用材料仍能完成抽取与溯源（新增能力 15）
- [ ] 实际使用/实际改善证据：材料未提供时如实标 `pending_human`，不得补写（收益 40）

## 6. 降级策略

| 场景 | 处理 |
| --- | --- |
| 空输入目录 | 退出码 0，写 `insufficient_evidence`，`uncertainty` 列出缺口 |
| 坏 JSON / 坏编码 | 捕获记入 `errors`/`degradations`，继续处理其余材料 |
| PDF 无 `pdftotext` | `degradations` 记"PDF 未解析"，不假装已读 |
| 缺参数/未知参数 | 缺省指向 `/input`、`/app/output`、`/app/work` |
| 写盘失败 | 降级写最小合法 `result.json`，进程不崩溃 |
| 材料不提供真实使用证据 | 三个维度中 `actual_use`/`actual_improvement` 标 `pending_human`，**不编造** |

## 7. 脚本调用（相对路径）

```bash
python3 scripts/main.py --help
python3 scripts/main.py --phase skeleton                     # 立即落盘骨架
python3 scripts/main.py --phase all                          # 发现 + 抽取 + 定稿
python3 scripts/main.py --input /input --output /app/output --work /app/work
python3 scripts/main.py --selfcheck                          # 校验 result.json
```

`scripts/`：`main.py`（入口/编排）、`contract.py`（输出契约与校验）、`textproc.py`（健壮 IO 与抽取）。仅用 Python 标准库。

## 8. 边界

- 一个 Skill 只做"材料→证据溯源的结构化产出"，不堆通用大而全能力。
- 没有真实材料时输出"材料不足"，不用示例填充。
- 定性论断（真实困难、开发理由、收益改善）需 Agent 依据材料补写并挂证据；脚本只做确定性的发现与抽取。
