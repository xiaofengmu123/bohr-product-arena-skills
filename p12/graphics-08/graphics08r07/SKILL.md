---
name: bio-count-errorbars-robust
description: 从生物实验样本计数材料（CSV/TSV/JSON/文本表格，或 case.json 内嵌数据）抽取组别、计数/均值、误差（SD/SEM/CI）与样本量 n，经可复核中间表示（plan.json、figure_model.json）确定性渲染带误差线与 n 标注的科研柱状图，导出可编辑分层 SVG 与 PNG/PDF，并产出带逐字证据溯源（locator+quote）与鲁棒性降级记录（degradation_level/guardrails/violations）的 result.json。本版定向强化鲁棒性：空输入、坏 JSON、坏编码、缺参数、超大文件、缺渲染器均优雅降级不崩溃。适用于样本计数柱状图与误差线图；不用于统计检验、机制图或论文正文写作。
version: 2.0.0
---

# 生物实验样本计数与误差线绘图（bio-count-errorbars-robust）

## 1. 角色与适用场景

负责「来源材料 → 结构化中间表示 → 可编辑图稿 → 合规导出件」的完整链路。适用：生物实验的样本计数柱状图、均值±误差（SD/SEM/CI）图、带样本量 n 标注的柱状图，以及同类的分类数据误差线图。

不适用：统计检验与统计方法选择、机制图/流程图、散点与回归拟合、海报美化、论文正文写作。判定成功看三点可检验标准：① 图中每个数值、误差、n 与单位都能逐字追溯到材料（locator+quote）；② 改数据后能重绘（改 figure_model.json 重跑 render）；③ 交付物同时含可编辑源文件、导出件与 result.json，且任何故障都被如实记录。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、输出约束（output_contract）。可能内嵌 `data/table/rows` 数据。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（CSV/TSV/JSON/文本表格）由 case.json 的 `materials/files/data_files` 指定，或散落在 `/input/` 下被自动发现。**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补组别、计数、误差、n 或单位。** 工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：含 `case_id`、题目 `output_contract` 要求的全部字段（缺值给 `null`/`[]`，不改名、不删未知键），并增补本包的溯源与鲁棒性字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "status": "ok|failed", "width_px": null, "height_px": null, "dpi": null, "color_space": "RGB", "font_check": "unknown", "tool": null, "note": ""}],
  "provenance": [{"element": "bar_Control", "kind": "bar", "evidence_id": "ev_001", "source_ref": "counts.csv", "mapping": "category=Control value=120 n=6 error_type=sem", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "data_row", "claim": "group=Control; value=120; error=8; n=6", "source_ref": "counts.csv", "locator": {"file": "counts.csv", "line": 2}, "quote": "Control,120,8,6", "status": "confirmed", "basis": "text", "maps_to": ["bar_Control"], "notes": ""}],
  "sources": [{"ref": "counts.csv", "path": "/input/counts.csv", "locator": "全表逐行", "used_for": "样本计数与误差线数据"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "scaffold", "detail": ""}],
  "intermediate_artifacts": [{"path": "plan.json", "kind": "plan"}, {"path": "figure_model.json", "kind": "figure_model"}, {"path": "evidence_map.json", "kind": "evidence_map"}],
  "robustness": {"guardrails": {}, "degradation_level": 0, "degradation_note": "", "recoveries": [], "violations": []},
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。字段语义见 `references/contract-checklist.md`，鲁棒性降级规范见 `references/robustness-guide.md`。

## 4. 中间表示与鲁棒性架构（本版核心设计）

- `plan.json`（抽取计划）：记录材料发现、表头→字段列映射与置信度、误差类型判定（SD/SEM/CI）及依据、开放问题。审阅者不看图也能判断抽取是否合理。
- `figure_model.json`（图模型）：已解析的组别、计数/均值、误差、n、单位、配色、图层开关，是渲染的**唯一事实来源**；渲染器不读原始材料，改 model 重跑即可重绘。
- `evidence_map.json`：每个数据行固化为一条证据（locator 文件:行号 + 逐字 quote）；SVG 图元用 `data-evidence-id`/`data-source-ref` 互指，可机器复核。
- **鲁棒性层**：所有 I/O 走 Outcome 字典（坏 JSON 保留行号列号）；资源护栏集中为 GUARDRAILS；形式化降级阶梯 `degradation_level` 0–4（full/minor/partial/minimal/blocked）由输入事实自动判定并映射 status；超大文件做前缀解析而非整体跳过；写盘失败回退 work_dir。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进**；任何阶段不等收尾才写文件。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial) + /app/work |
| 1 抽取建模 | 3–7 min | ≤20 | 实际材料 → plan.json + figure_model.json + evidence_map.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_model.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用，全部只用 Python 标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也先写 `status=partial/failed` 骨架；空输入写 `insufficient_evidence`。
2. **抽取**：`python scripts/main.py extract ...` 发现材料并解析数据表（护栏截断），写 `/app/work/extraction_report.json`；读实际文本核对组别/计数/误差/n/单位，再 `python scripts/main.py plan ...` 生成列映射与决策。
3. **建模**：`python scripts/main.py model --plan /app/work/plan.json ...` 生成 `figure_model.json` 与 `evidence_map.json`（locator+quote 逐行固化）。
4. **渲染**：`python scripts/main.py render --model /app/work/figure_model.json --svg /app/output/figure.svg`。
5. **导出**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py merge --result ... --evidence ... --model ...`，逐条过 §6 清单，补 limitations，置 status。也可用 `python scripts/main.py run` 一键执行全流程。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→模型→图稿→导出」，不是套模板插画
- [ ] 每组计数/均值、误差、n、单位与来源逐项一致（SD≠SEM≠CI，不混用）
- [ ] 图中不出现材料中不存在的组别/数值/单位；误差方向正确（上下界不颠倒）
- [ ] 图例项、配色、坐标轴与数据表逐项一致（legend 与 series 同源）
- [ ] 覆盖标题、坐标轴、柱、误差线、n 标注、单位、图例、图注等必要元素
- [ ] provenance/evidence_map 每条带 locator+逐字 quote，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 figure_model.json 重跑 render，不改渲染代码）
- [ ] 输出分图层可编辑 SVG（`<g id=grid/axes/bars/errorbars/annotations/x-category-labels/legend/notes>`），改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字/表格→实体关系清单的抽取方法可说明（plan.json 记录列映射与置信度）
- [ ] 数据表驱动图例与误差线重绘（legend 与 series 同源，error_type 由列名判定）
- [ ] 导出前 validate 真实运行（脚本产出可打开性校验结果）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图（`python scripts/main.py run` 一键可跑）
- [ ] 重复运行稳定产出（固定调色板、确定性布局、无随机）
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] 模板/配色/误差线规范/导出预设/鲁棒性护栏可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注（鲁棒性重点）

- 空输入 → `status=insufficient_evidence`，写 uncertainty，不画示例填充。
- 坏 JSON / 坏编码 → 记录 parse_error（行号/列号）或编码回退到 degradations，继续处理其余材料，不崩溃。
- 超大文件 → 前缀解析（前 2MB）+ 截断记录；CSV 末行不完整则丢弃短尾行，绝不整体静默跳过。
- 缺误差列 → 不画误差线并在 uncertainty 说明；误差类型未标明（仅「error」列）记 `unspecified`，图注提示人工确认；绝不臆造 SD/SEM/CI 数值。
- 缺 n 列 → 不标注 n，不在图中猜样本量。
- 缺导出渲染器（rsvg-convert/inkscape/chromium）→ 保留 SVG 源文件，export_files 记 `failed+reason`，status=partial，不伪造 PNG/PDF。
- 写盘失败 → 回退 work_dir 写 result.json，violations 记录；材料矛盾/缺失 → 写 uncertainty 与 pending_human；不虚构引用、DOI、数值，不伪造评测分数与运行结果。

## 8. 脚本调用

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 探测）：

- `python scripts/main.py run --input /input --out /app/output --work /app/work`
- `python scripts/main.py scaffold|extract|plan|model|render|export|validate|merge ...`
- `python -B scripts/selftest.py`（交付前自检）

缺省路径：`--input /input`、`--out /app/output`、`--work /app/work`。本地自检可传临时目录覆盖。缺参数/未知子命令按 argparse 标准行为处理，无子命令打印帮助并退出 0。
