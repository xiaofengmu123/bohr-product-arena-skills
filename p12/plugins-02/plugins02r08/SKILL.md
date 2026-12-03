---
name: research-collab-plugin
description: 把一个科研协作中双方配合不顺畅的环节，转化为可在 DeepSeek Harness 安装、启用并运行的 DSH 插件。分析协作断点与角色分工，生成插件（SKILL.md + 脚本）、脱敏样例、README 与可复核的 result.json/证据映射。当输入是一个“科研协作插件”案例（文献筛选、配图核对、数据交接等）且需要产出完整插件包时使用。
version: 1.0.0
---

# 科研协作插件生成 Skill

## 1. 角色与何时使用

本 Skill 扮演“科研协作插件设计者”。给定一份原始案例（`case.json` + `task.md`），本 Skill 负责：
1. 定位成员共同研究什么、配合在哪一步出了问题、对研究有什么影响；
2. 把该环节落成一个可安装、可复测、可由合作者接着使用的 DSH 插件；
3. 产出诚实、可复核的 `result.json` 与证据映射，不编造任何实际使用记录或评分。

适用：输入为“改进课题组科研协作流程”类案例。不适用：一次性脚本、纯问答、已有现成插件只需照抄。

## 2. 输入契约

运行时输入目录为 `/input`，产物目录为 `/app/output`，工作目录为 `/app/work`。

- **先发现，不假设文件名**：扫描 `/input` 下的 `case.json`、`task.md`、`materials/`、`notes.md` 等全部文件；`case.json` 与 `task.md` 是主材料，其余为辅助材料。
- **容错读取**：文本按 `utf-8-sig` 读取并降级到 `utf-8`/`gb18030`；坏 JSON、坏编码不崩溃，记录到 `errors`/`degradations`，其余材料继续处理。
- **大小上限**：单文件 > 2MB 跳过并记录。
- **契约回填**：若 `case.json`/`task.md` 存在 `output_contract`，必须原样回填其全部键（缺值给 `null`/`[]`，不改名、不删未知键）；若不存在，则使用本 Skill 第 3 节定义的标准契约。

## 3. 输出契约

必须产出 `/app/output/result.json`，至少包含以下字段：

| 字段 | 说明 |
| --- | --- |
| `case_id` | 从 case 材料提取的编号，缺失则 `"unknown"` |
| `status` | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `title`、`scenario_type`、`summary` | 案例标题、协作类型、一段摘要 |
| `problem_analysis` | 科研问题与插件价值：`roles`（分工）、`handoff_pain`（配合卡点）、`research_impact`（对研究影响）、`development_rationale`（接入 DSH 的理由）、`evidence`（逐字证据） |
| `plugin` | 插件解决问题能力：`name`、`type`、`description`、`added_capability`（新增能力）、`reliability`（结果如何核对）、`files`（产物文件）、`workflow`（成员交接方式） |
| `real_use` | 真实使用与科研收益：`collaborator_evidence`、`measured_improvement`、`cost_accounting`；无真实合作者材料时一律 `not_reported`，写入 `pending_human`，**禁止编造** |
| `sources` | 证据映射，每项含 `locator` + 逐字 `quote` |
| `uncertainty`、`change_log`、`errors`、`degradations`、`pending_human`、`runtime` | 诚实标注与运行记录 |

主产物还应包括（写入 `/app/output/`）：

- `plugin/SKILL.md` + `plugin/scripts/*.py`：可直接被 DSH 加载、可运行的插件本体；
- `README.md`：实测 DSH 版本、依赖、安装/调用方法、材料交接方式、复测方法；
- `sample/`：可分享的脱敏样例（供评委复测，明确标注“样例”并说明如何替换为真实材料）；
- `evidence_map.json`：每个关键结论/产物 ↔ 材料逐字片段的映射。

## 4. 执行流程（总预算 900 秒、≤64 次模型请求）

**第 0 步（≤1 分钟，先落盘骨架）**：运行
`python3 -B scripts/main.py --input /input --output /app/output --work /app/work`
脚本立即写入合法的 `result.json` 骨架与全部占位产物；即使后续进程中断，`result.json` 也已存在且可解析。这一步不允许失败，失败则先修脚本或降级。

**第 1 步（1–3 分钟，分析）**：读 `work/facts.json` 与原文，确认协作类型（`literature_screening` / `figure_verification` / `data_handoff` / `generic`），补齐分工、卡点、科研影响；每个结论配逐字 `quote`。输出：完善后的 `work/facts.json`（增量编辑 `result.json`）。

**第 2 步（3–12 分钟，生成插件）**：基于类型模板生成/完善 `plugin/` 插件本体、`README.md`、`sample/`；确保另一位成员能“接着使用、核对或补充”。只做增量改进，不复写已落盘的骨架。

**第 3 步（12–14 分钟，自检）**：运行 `python3 -B scripts/check.py --input /input --output /app/output`，按第 5 节清单逐项修复。

**第 4 步（14–15 分钟，收尾）**：回填 `change_log`、`runtime`、`status`；`status` 取真实能支撑的档位，材料不足即 `insufficient_evidence`/`partial`。

每步输入为上一步产物，输出写入对应文件。请求预算紧张时：优先保证 `result.json` 合法 + `plugin/SKILL.md` + `README.md` 三件套完整，其余可降级。

## 5. 自检清单（对应评分维度）

- [ ] `result.json` 可被 `json.loads` 解析，含 `case_id` 与 `status`，`status` 取值合法；
- [ ] 若输入含 `output_contract`，其全部键已原样回填；
- [ ] **科研问题与插件价值（30）**：`problem_analysis` 写清成员分工、配合卡点、科研影响、接入 DSH 理由，且每项有 `quote` 指回材料；
- [ ] **插件解决问题能力（30）**：`plugin/scripts/*.py` 语法正确、可被 `python3` 执行；换一份样例输入仍能走通（`added_capability` 与 `reliability` 表述有据）；
- [ ] **真实使用与科研收益（40）**：`real_use` 三字段要么有材料佐证，要么为 `not_reported` 并列入 `pending_human`；未伪造批注/修订记录；
- [ ] 主产物存在且格式合法：JSON 可解析、Markdown 可读、Python 无语法错误；
- [ ] 空输入目录：退出码 0，`result.json` 状态为 `insufficient_evidence`，列出缺口；
- [ ] 同一输入重复运行结果一致（脚本确定性、固定随机种子）；
- [ ] `change_log` 记录每次改动，`runtime` 记录起止时间。

## 6. 降级策略

- **缺数据/缺材料**：不编造结论；`status` 降为 `partial` 或 `insufficient_evidence`，缺项写入 `pending_human`（如“需要真实合作者的批注/修订记录”）。
- **缺软件/缺依赖**：本 Skill 只依赖 Python 标准库；若环境无法运行 Python，则手写最小合法的 `result.json`（含 `case_id`、`status`、`limitations`）并注明无法生成插件。
- **写盘失败**：降级到最小合法产物，不让进程崩溃；失败原因写入 `errors`。
- **冲突信息**：同一指标两处材料不一致时，两处都记录并标 `source_conflict`，不隐藏。
- 所有限制必须如实写入 `limitations`/`degradations`，**严禁编造评测分数或伪造运行结果**。
