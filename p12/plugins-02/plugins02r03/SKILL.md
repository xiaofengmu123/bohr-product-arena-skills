---
name: research-collab-handoff
description: 把课题组多人协作中的交接环节（两人独立筛文献后的分歧合并、配图与原图对应关系核对、材料与结论交接）沉淀为可复核产物：合并差异、逐条证据溯源、写全 result.json 契约字段。当输入 /input 含 case.json 与 task.md 及协作材料、需要产出可被下一位成员接续使用的记录时使用。
version: 1.0.0
---

# 科研协作交接 Skill（research-collab-handoff）

## 1. 角色与何时使用

本 Skill 面向"一位成员留下材料或结论，另一位成员据此核对、补充或接着工作"的科研协作环节。典型场景：

- **文献筛选合并**：两位研究者各自记录每篇文献的保留/排除与理由，Skill 按文献编号合并，只把意见不同的文章单列，供讨论后记录最终决定。
- **配图核对**：制图者把稿中每幅小图关联原图并标出裁剪区域，合作者据此核对"图 2B 截的是原图哪一块"，并可追加批注。
- **一般交接**：无法识别上述场景时，按原始材料归档并生成证据溯源，供人工确认协作类型。

当 `/input` 下存在 `case.json` 与 `task.md`（以及可能的 `materials/`），且任务要求把协作材料转化为可复核产物并写 `/app/output/result.json` 时使用本 Skill。不适用于一次性脚本或纯问答。

## 2. 输入契约

- 运行时原始输入位于 `/input/case.json` 与 `/input/task.md`；协作材料可位于 `/input` 任意子目录（如 `materials/`、`notes.md`、`*.csv`、`*.json`）。
- **先发现，不假设固定文件名/键名**：脚本扫描输入目录，识别 JSON/JSONL/CSV/TSV/Markdown/文本文件；单文件超过 2MB 跳过并记入 `degradations`。
- 文本按 `utf-8-sig → utf-8 → gb18030 → latin-1` 顺序容错解码；坏 JSON 退化为 JSONL 逐行解析并记入 `errors`。
- `case.json` 中的 `output_contract`（或 `outputContract`/`output`/`contract`/`result_schema`）为输出契约，必须**原样回填全部键**，缺值填 `null`；无契约时使用内置默认字段。
- 运行参数：`--input`（默认 `/input`）、`--output`（默认 `/app/output`）、`--work`（默认 `/app/work`）。

## 3. 输出契约

所有产物写入 `/app/output/`，其中 `result.json` 为必产物，结构如下：

- `case_id`：从 `case.json` 的 `case_id/id/challenge_id` 或 `task.md` 的 `challenge_id` 提取，取不到时为 `unknown`。
- 题目 `output_contract` 的**全部字段**：按字段名与产物名匹配回填，匹配不到的填 `null`（不删键、不改名）。
- `status`：`ok | partial | insufficient_evidence | input_error`，诚实标注。
- `scenario`：`screening_merge | figure_verification | general_handoff`。
- `deliverables`：`[{name, path, format}]`，路径为输出目录内相对路径。
- `sources`：输入文件清单（路径、类型、编码、字节数）。
- `evidence`：每条关键结论的 `{path, role, locator, quote}`，`quote` 为材料逐字片段。
- `uncertainty` / `pending_human` / `errors` / `degradations`：缺口、待人工决定、异常、降级记录。
- `change_log`：逐步时间戳（骨架→发现→场景→定稿），供复核过程。
- `runtime`：起止时间与耗时。

主产物格式要求"可打开、可编辑、可复现"：文本给 `.md`/`.json`/`.csv`。常见产物：`merged_screening.csv`、`disagreements.csv`、`disagreements.md`、`screening_report.md`、`figure_map.json`、`figure_verification.md`、`handoff_report.md`、`evidence_map.json`。

## 4. 执行流程（总预算 900 秒、约 64 次模型请求）

按以下阶段执行，**前 3 分钟必须已落盘一版 `result.json` 骨架**，之后只做增量改进：

1. **骨架落盘（0–3 分钟，1–2 次请求）**：运行 `python3 -B scripts/main.py --skeleton-only --input /input --output /app/output --work /app/work`，确保 `/app/output/result.json` 存在且含 `case_id`、`status=partial` 与全部契约键（值为 `null`）。
2. **全量处理（3–6 分钟，1–3 次请求）**：运行 `python3 -B scripts/main.py --input /input --output /app/output --work /app/work`，完成发现、场景识别与产物生成。
3. **复核产物（6–12 分钟，剩余请求）**：读取 `result.json` 与各产物，按第 5 节自检清单逐条核对；缺项仅通过补充证据或修正脚本完善，**不编造数据**。
4. **收尾（最后 2 分钟）**：确认 `result.json` 合法、产物齐全，记录最终 `status` 与 `change_log`。

每阶段输入为上一阶段产物，输出为更新后的 `/app/output/result.json` 与主产物；若中途异常，保留已有骨架即最小合法产物。

## 5. 自检清单（对应评分维度，逐条勾选）

- [ ] **真实困难**：`result.json.sources` 与 `evidence` 能指回原始材料，说明成员共同研究内容与配合点。
- [ ] **开发理由**：`scenario` 与产物切合题面两种协作环节（筛选合并/配图核对）之一，而非泛化问答。
- [ ] **新增能力**：`deliverables` 至少有一项可供下一位成员直接使用（合并表/分歧清单/配图对应/交接报告）。
- [ ] **结果可靠**：同一输入重复运行 `main.py` 结果一致（确定性排序、无随机数）；换一份材料或修订一次仍走通。
- [ ] **契约完整**：`result.json` 含 `case_id`、`output_contract` 全部字段、`status/sources/uncertainty/change_log`。
- [ ] **证据溯源**：每个关键数值/结论有 `locator` 与逐字 `quote`；冲突信息不隐藏。
- [ ] **格式合法**：`result.json` 可 `json.load`；CSV 可解析；Markdown 可读。
- [ ] **健壮性**：空输入、坏 JSON、坏编码、缺参数、写盘失败均退出码 0 且给出合法结果。

## 6. 降级策略

- **缺数据/缺材料**：`status=insufficient_evidence`，`pending_human` 列出缺口，不生成示例答案、不填充假数值。
- **缺软件/环境异常**：本 Skill 只用 Python 标准库；若 Python 不可用，在 `errors` 标注并停止，不伪造运行结果。
- **无法归一化的结论/未知字段**：记入 `uncertainty`，原值保留在 `evidence.quote`，不得擅自改写。
- **处理异常**：`main.py` 捕获后降级为 `general_handoff` 并写 `errors`，始终保留合法 `result.json`。
- **限制声明**：所有未确认信息写 `pending_human` 或 `not_reported`，不虚构引用、DOI、数值或评分。

## 7. 证据溯源规则

- 每个关键结论、数值、合并/对应关系都要有 `{path, role, locator, quote}`；`locator` 采用 `文件名#列@行` 或 `文件名|JSON路径`。
- 同一指标两个来源不一致时两处都记录，并在 `uncertainty` 标 `source_conflict`，不静默取舍。
- `quote` 必须是源文件逐字片段（可截断并加省略号），不得改写。

## 8. 文件与脚本

- `SKILL.md`：本说明（调用方式、契约、异常处理、自检）。
- `scripts/main.py`：入口，负责骨架、场景编排与 `result.json` 组织。
- `scripts/engine.py`：发现、解析、场景识别、产物生成与证据溯源（纯标准库）。
- `references/contract.md`：输入/输出契约与场景字段规范。
- `references/checklist.md`：评分维度对应关系与降级检查表。

调用示例：

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
python3 -B scripts/main.py --help
```
