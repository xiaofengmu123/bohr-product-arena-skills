---
name: sci-research-collaboration
description: 改进课题组科研协作流程的 DSH Skill。把两位或多位研究者留下的筛选记录、配图/原图核对记录、批注或文件交接材料做发现、合并、对账与证据溯源，标出分歧并落成可复核的共同产物。当需要让一位成员留下的材料、证据或方法被另一位接着使用、核对或补充时使用。
version: 1.0.0
---

# 科研协作插件：合并、对账与证据溯源

## 1. 角色与何时使用

本 Skill 面向"课题组成员先后或并行处理同一批材料、需要交接并核对"的科研协作环节。典型场景：

1. 两人独立筛选同一批文献，需要合并结果、只列出判断不一致的文章并记录最终决定；
2. 制图者与审稿者核对论文配图（如图 2B）对应原图的哪一块，标出裁剪区域、合并批注；
3. 一般性文件交接：一方产出数据/方法/结论，另一方核对并补充。

**何时使用**：当 /input 下出现 case.json + task.md，任务描述属于"合并两份协作记录、对账分歧、形成共同产物并给出证据溯源"时调用。**不适用**：纯一次性脚本或纯聊天问答，直接写脚本即可，不必用本 Skill。

## 2. 输入契约

- 运行时固定目录：原始输入在 `/input/`，产物写 `/app/output/`，中间产物写 `/app/work/`。
- 输入至少含 `/input/case.json` 与 `/input/task.md`；附加材料可能在 `/input/` 根目录或 `/input/materials/`，文件名与键名**不假定**（可能是 `reviewer_a.csv`、`screening.json`、`panels.yaml`、`notes.md` 等）。
- 读取一律按 `utf-8-sig` 优先，容错降级（GB18030、坏 JSON、BOM、超 2MB 文件跳过并记录），**不崩溃**。
- `case.json` 若含 `output_contract`，其全部键须**原样回填**进 result.json：缺值给 `null`/`[]`，不改名、不删未知键。本题 challenge.json 未提供 `output_contract`（`human_review_only`），故以第 3 节字段为基线契约。

## 3. 输出契约（必须落盘 /app/output/result.json）

result.json 至少包含以下字段；`status` 取值 `ok | partial | insufficient_evidence | input_error`，必须诚实：

- `case_id`（从 case.json 的 `id`/`case_id` 或 task.md 的 `challenge_id:`/`case_id:` 提取，缺则用文件名哈希，不得编造）
- `title`、`task_type`（`literature_screening | figure_review | generic_handoff | unknown`）
- `status`、`artifacts`（主产物，相对 /app/output 的路径 + 类型 + 说明）
- `evidence_map`：每项含 `locator` + `quote`（逐字片段）与 `verified`；关键结论/数值/分歧都必须指回材料原文
- `disagreements`、`decisions`、`contributions`（各成员的贡献与交接，对应"新增能力/实际使用"评分维度）
- `sources`（用到的源文件）、`uncertainty`（不确定点与假设）、`pending_human`（需人工确认项）
- `limitations`（诚实标注的限制）、`change_log`（分步记录）、`runtime`（起止、秒、模型请求数）
- `errors`、`degradations`、`warnings`
- 若 `case.json` 提供 `output_contract`，将其全部键回填在 result.json 顶层。

**主产物可编辑、可复核**：文本类给 `.md`/`.json`/`.csv`；图形类给可编辑 SVG + PDF。禁止编造评估分数、引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

前 3 分钟（180 秒）内**必须先落盘一版合法 result.json 骨架**，之后只做增量改进，任何中途异常都留下可读产物。以下命令均以 Skill 根目录（如 `/skills/weekly-skill`）为工作目录，使用相对路径 `scripts/discover.py`。

| 步骤 | 动作 | 输入 → 输出 | 预算 |
|---|---|---|---|
| 0 发现 | `python -B scripts/discover.py --input /input --output /app/output --work /app/work` | /input → 骨架 result.json + work/discovery.json | ≤60s、≤2 请求 |
| 1 判定 | 读 discovery.json 与 task.md，判定 task_type、参与者、材料形态，写 work/analysis.json 骨架 | discovery.json → analysis.json 草稿 | ≤120s、≤6 请求 |
| 2 对账 | `python -B scripts/reconcile.py --work /app/work --output /app/output`，确定性合并结构化筛选/配图数据 | 材料 + discovery.json → work/reconciliation.json | ≤180s、≤12 请求 |
| 3 增量 | 逐条核对分歧，补 evidence_map（locator+quote）、decisions、contributions，回填 analysis.json | reconciliation.json + 原文 → analysis.json | ≤300s、≤24 请求 |
| 4 定稿 | `python -B scripts/reconcile.py ... --finalize` 合并 analysis.json 生成最终 result.json 与 artifacts | analysis.json → result.json + artifacts/*.md|json | ≤180s、≤12 请求 |
| 5 自检 | `python -B scripts/selfcheck.py --output /app/output`，据清单修正后重跑 | result.json → 校验报告 | ≤60s、≤8 请求 |

每步完成后追加 `change_log` 条目（step、action、at、status）。骨架一旦写入，后续一律增量更新，不删除已落盘字段。

## 5. 自检清单（逐条勾选，对应评分维度）

**科研问题与插件价值（30 分）**
- [ ] case.json/task.md 能说明成员共同研究什么、配合在哪一步出问题、对研究有何影响（真实困难）
- [ ] 说明本插件接入了哪些原有共享工具/脚本/Skill，哪项协作操作值得接入 DSH（开发理由）

**插件解决问题的能力（30 分）**
- [ ] 一位成员留下的材料/证据/方法，另一位能通过本 Skill 接着使用、核对或补充（新增能力）
- [ ] 共同产物与各自贡献可核对；换一份适用材料或修订一次仍能走通（结果可靠）

**真实使用与科研收益（40 分）**
- [ ] `contributions`/`change_log` 记录了至少一位实际合作者的产物或批注（实际使用）
- [ ] 对比原流程，能核实减少追问/返工/错用；计入整理与核对成本后收益仍成立（实际改善）

**产物合规**
- [ ] result.json 存在、JSON 合法、case_id 非空、status 合法
- [ ] evidence_map 每项有 locator + quote，且 quote 能在源文件中查到（verified）
- [ ] artifacts 文件真实存在、可打开（SVG 可解析 / PDF 以 `%PDF-` 开头 / MD-JSON-CSV 非空）
- [ ] 冲突信息未隐藏，已标 `source_conflict`；未编造数据/分数/引用

## 6. 降级策略（缺数据/缺软件时必须如实标注）

- **空输入目录**：退出码 0，写 `insufficient_evidence`，列出缺口，不抛异常、不编造。
- **坏 JSON/坏编码/超限文件**：捕获并写入 `errors`/`degradations`，继续处理其余材料。
- **缺参数**：`--input/--output/--work` 缺省分别指向 `/input`、`/app/output`、`/app/work`。
- **无结构化数据可合并**：降级为"证据装配"模式——仅生成 evidence_map、contributions 与 pending_human，`status=partial`，并说明缺什么。
- **缺软件**：本 Skill 只依赖 Python 标准库，无需第三方包；如需转 PDF/SVG 而工具缺失，标注 `limitations` 并保留可编辑中间产物。
- **写盘失败**：降级写最小合法 result.json（case_id + status + errors），不让进程崩溃。
- **重复运行**：同一输入两次运行结果一致（固定随机种子、确定性排序；时间戳只记事实时间，不影响判定结果）。
