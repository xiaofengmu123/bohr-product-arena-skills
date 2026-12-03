---
name: research-plugin-designer
description: 从研究者的一项工作流痛点与材料出发，产出可在 DeepSeek Harness 中安装运行的科研插件设计、证据溯源映射与 result.json。当需要把某个科研环节沉淀为可复用 Skill 时使用。
version: 1.0.0
---

# 科研插件设计器

## 1. 角色与何时使用

把研究者的一项具体科研工作流痛点（读文献、整理史料、实验分析、科研写作等）沉淀为**可安装、可复现、可复核**的插件设计。适用：材料里能指出"现有工具在哪一步漏证据、引入错误、或费人工"，且需要产出可重复调用能力的场景。不适用：一次性脚本、纯聊天式问答。

核心要求不是写得多，而是：**输入可解析、输出可复核、失败可解释、重复运行一致**。

## 2. 输入契约

- 运行时原始输入在 `/input/case.json` 与 `/input/task.md`；`/input/` 下其余文件为材料（文件名不固定，需扫描识别）。
- 若 `case.json` 含 `output_contract` 键，其全部字段必须**原样回填**（缺值给 `null`/`[]`，不改名、不删未知键）；无此键时使用默认契约 `plugin_files / sample_artifact / actual_result / readme`。
- 文本按 `utf-8-sig -> utf-8 -> latin-1` 容错读取；单文件 >2MB 跳过并记录；坏 JSON / 坏编码降级不崩溃。
- 产物写入 `/app/output/`；临时文件写入 `/app/work/`。脚本缺省参数即为这些路径。

## 3. 输出契约

必须产出 `/app/output/result.json`，含：

1. `case_id`（优先取 case.json 显式 id）；
2. 题目 `output_contract` 的全部字段（顶层原样回填）；
3. `status`（`ok | partial | insufficient_evidence | input_error`）；
4. `sources`（每条 `{locator, quote, source, kind}` 逐字摘录）；
5. `uncertainty`（不确定性与缺口）、`change_log`（每次落盘/改动的 `{time, action, reason}`）。

另须产出 `plugin_design.md`（插件设计正文）与 `evidence_map.json`（证据 → 六维度映射）。字段细节见 `references/contract.md`。

## 4. 执行流程（总 900 秒、≤64 次模型请求）

| 步骤 | 输入 → 输出 | 预算 |
| --- | --- | --- |
| 1 落盘骨架 | `/input` → 运行 `python3 -B scripts/main.py bootstrap --input /input --output /app/output` | ≤60s / ≤4 请求 |
| 2 抽取证据 | 骨架 + 材料 → 运行 `python3 -B scripts/main.py run`（生成证据池、`plugin_design.md` 脚手架、`evidence_map.json`） | ≤120s / ≤8 请求 |
| 3 设计推理 | 证据池 → 阅读原文，填写 `plugin_design.md` 六个维度的推理段（见第 5 节） | ≤300s / ≤20 请求 |
| 4 完善产物 | 推理结论 → 编辑 `plugin_design.md`、把契约字段写回 `result.json`、可另建 `/app/output/plugin/` 下插件文件 | ≤180s / ≤16 请求 |
| 5 自检定级 | 产物 → 运行 `python3 -B scripts/main.py check --output /app/output`，再运行 `finalize` 定级 | ≤120s / ≤8 请求 |

预留 ≤120s / ≤8 请求用于重跑或补充证据。**前 3 分钟内必须先由 `bootstrap` 落盘一版 result.json 骨架，之后只做增量改进**，每次改动记入 `change_log`。

脚本调用用相对路径（从 Skill 根目录运行）；若 Harness 不在根目录，改用 `python3 -B /skills/weekly-skill/scripts/main.py ...`。

## 5. 设计推理要点（对应六个评分维度）

在 `plugin_design.md` 中逐段填写，并回指 `evidence_map.json` 里的 `locator + quote`：

1. **真实困难（research_problem）**：研究者研究什么、卡在哪一步、对后续研究有何影响。
2. **开发理由（development_rationale）**：结合原做法，说明哪一步值得改进、为何选此插件形式。
3. **新增能力（new_capability）**：插件输入/输出契约与关键步骤，能在 DSH 中完成的具体科研操作。
4. **可靠性（reliability）**：每个关键结论回指材料片段；冲突并列标 `source_conflict`；换一份适用材料仍能完成任务。
5. **实际使用（actual_use）**：产物用在研究者哪一步研究。
6. **实际改善（actual_improvement）**：与原做法比，质量提高、错误或工作量减少（计入复核成本）。

## 6. 自检清单（逐条可勾选）

- [ ] `python3 -B scripts/main.py --help` 退出码 0
- [ ] 空输入目录返回 `insufficient_evidence`，退出码 0，不抛异常
- [ ] 坏 JSON / 坏编码记入 `errors`/`degradations`，继续处理其余材料
- [ ] `result.json` 含 `case_id` + `status` + 契约字段 + `sources`/`uncertainty`/`change_log`
- [ ] 每项关键结论有 `locator` + 逐字 `quote`，冲突并列
- [ ] 无虚构引用/DOI/数值；缺失写 `pending_human` 或 `not_reported`
- [ ] 前 3 分钟已落盘骨架，之后仅增量改进并记 `change_log`
- [ ] `check` 与 `finalize` 均退出码 0，`finalize` 的 status 与产物实际内容一致

完整清单见 `references/checklist.md`。

## 7. 降级策略（不允许编造）

- **缺软件**：只用标准库，无第三方依赖。
- **缺数据**：`status=insufficient_evidence` 并列出缺口，不生成示例填充。
- **坏编码/坏 JSON**：降级或跳过，记入 `degradations`，继续处理其余材料。
- **写盘失败**：降到最小合法 `result.json`（`{case_id, status:input_error, errors}`），不崩溃。
- **缺关键字段**：写 `pending_human` 或 `not_reported`，严禁编造评测分数或伪造运行结果。
