---
name: research-collab-plugin
description: 把一段科研协作卡点（双人文献筛选、图表裁剪核对等）转成可在 DeepSeek Harness 安装、复测、交接的插件交付物：问题分析、插件规格、合并/核对产物、证据溯源与自检。当需要为课题组协作环节产出或复核 DSH 插件时使用。
version: 1.0.0
---

# 科研协作插件设计（research-collab-plugin）

## 1. 角色与何时使用

本 Skill 解决一类任务：**把“成员之间要配合、实际走不顺畅”的科研环节，做成可交接、可复测的 DSH 插件交付物**。典型场景是双人独立筛同一批文献后合并分歧（任务题面 3% 不一致）、合作者核对配图裁剪区域与原图位置（PERIKLES/OMERO.figure 场景）。

当 `task.md` 描述协作卡点、`case.json` 携带研究材料或评分契约时使用本 Skill。产出不是泛泛的设计稿，而是四类可复核文件：问题分析、插件规格、合并/核对产物、证据映射。

## 2. 输入契约

运行时输入目录为 `/input`，至少含 `case.json` 与 `task.md`，可选 `materials/` 子目录（文献表、截图映射、批注等）。**不假设固定文件名**：脚本扫描目录发现材料，按 `utf-8-sig` 读取并容错（BOM、坏编码、坏 JSON 降级不崩溃）；单文件超 2MB 跳过并记入 `degradations`。

脚本默认参数指向 `/input`、`/app/output`、`/app/work`，可被 `--input/--output/--work` 覆盖。所有产物写 `/app/output/`，中间态写 `/app/work/`。若存在 `output_contract`，必须**原样回填其全部键**：缺值给 `null`/`[]`，不改名、不删未知键；本包默认契约见 `references/contract.md`。

## 3. 输出契约

必须产出 `/app/output/result.json`，含以下键（字段定义见 `references/contract.md`）：

- `case_id`、`status`（`ok | partial | insufficient_evidence | input_error`）
- 评分维度证据：`problem`（真实困难）、`rationale`（开发理由）、`capability`（新增能力）、`reliability`（结果可靠）、`usage`（实际使用）、`improvement`（实际改善）——与题面 30/30/40 三维度一一对应
- `deliverables`（插件文件、样例、实际协作产物、README 四类）
- `sources`、`uncertainty`、`change_log`（题目附加字段）、`pending_human`、`errors`、`degradations`、`runtime`

证据硬要求：每个关键结论/数值/图元都要指回材料中的**逐字片段**（locator + quote），写入对应字段的 `evidence` 或顶层 `sources`；冲突信息两条都记并标 `source_conflict`；不虚构引用、DOI、数值，缺失写 `pending_human` 或 `not_reported`。

## 4. 执行流程（总预算 900s、≤64 次模型请求）

**铁律：前 3 分钟内必须落盘一版 `result.json` 骨架，之后只做增量改进。** 骨架由 `scaffold` 一步完成（秒级），任何中途异常都不会留下不完整产物。

| 步骤 | 时间 | 输入 → 输出 | 动作 |
|---|---|---|---|
| 0 落骨架 | 0–30s | `/input/*` → `result.json`(partial) + `work/state.json` | `python3 scripts/main.py scaffold` |
| 1 判场景 | 0–90s | `task.md`+`case.json` → 判断 `scenario`(screening/figure/other) | 读题面，确认协作双方与卡点 |
| 2 扫证据 | 30–180s | 材料文件 → `work/evidence_candidates.json` | `python3 scripts/main.py evidence`，逐字引文候选 |
| 3 跑确定算子 | 90–240s | 材料表 → `consensus.csv`/`verification.md` | 文献分歧用 `scripts/merge_screen.py`，配图核对用 `scripts/verify_figure.py` |
| 4 写定性分析 | 180–600s | 证据候选 → `analysis.md`+`plugin_spec.md`+`README.md`，回填 `state.json` | 用 `python3 scripts/main.py set --patch '{…}'` 增量写，每条结论附 locator+quote |
| 5 定稿 | 600–840s | `state.json` → `result.json`+`evidence_map.json`+自检报告 | `python3 scripts/main.py finalize`，修复失败项 |
| 6 终检 | 840–900s | 自检清单 → 终版 | 未完成就诚实降级 status，不硬填 |

缓存纪律：材料读完一次后缓存在 `work/`，不要重复整读；每步只在既有产物上增量改。64 次请求优先用于定性分析与证据核对，不用于反复读文件。

## 5. 自检清单（对应评分维度，逐条勾选）

- [ ] **科研问题与插件价值(30)**：`problem.shared_goal/friction_point/research_impact` 均非空且各带一条逐字证据
- [ ] **科研问题与插件价值(30)**：`rationale.existing_tools/dsh_value` 说明结合了原有工具/脚本/Skill
- [ ] **插件解决问题(30)**：`capability.handoff/reuse` 写明一位成员的产物另一位如何接着用/核对/补充
- [ ] **插件解决问题(30)**：`reliability.attribution/reproducibility` 可核对各人贡献，换材料/修订一次仍走通
- [ ] **真实使用与收益(40)**：`usage.collaborator_record` 指向至少一位合作者完成的那一步产物
- [ ] **真实使用与收益(40)**：`improvement.before/after/measured_gain` 对照原流程写清减少追问/返工/错用
- [ ] **契约完整**：`result.json` 是合法 JSON，含 `case_id`、全部契约键、`status/sources/uncertainty/change_log`
- [ ] **证据溯源**：`evidence_map.json` 中每条结论都有 locator + 逐字 quote，无空引文
- [ ] **不编造**：任何缺数据处标 `pending_human`/`not_reported`，无虚构分数/引用/DOI
- [ ] **可复现**：同一输入重跑结果一致；`python3 scripts/main.py --help` 退出码 0
- [ ] **空输入健壮**：空目录退出码 0、`status=insufficient_evidence`、不抛异常

## 6. 降级策略

- `case.json` 损坏/不可解析：`status=input_error`，`errors` 记录，仍写合法 `result.json`
- 输入目录为空：`status=insufficient_evidence`，退出码 0，不抛异常
- 缺研究材料：`status=insufficient_evidence`，`pending_human` 列出缺口，**不示例填充**
- 坏 JSON/坏编码：捕获入 `errors`/`degradations`，继续处理其余材料
- 缺软件：脚本只用 Python 标准库；若某算子失败，记 `degradations` 并降级到最小合法产物
- 写盘失败：降级到最小 `result.json`，不让进程崩溃
- 协作全由作者模拟或无法核实时，`usage`/`improvement` 如实标 `not_reported`，不虚构“实际使用”

## 7. 边界

一个 Skill 只解决“协作卡点 → 插件交付物”这一类任务，不做通用大而全。脚本调用一律用相对路径 `scripts/main.py`（以本目录为工作根）。详细字段定义与逐条评分映射见 `references/contract.md` 与 `references/checklist.md`。
