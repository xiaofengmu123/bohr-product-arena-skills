---
name: research-workflow-plugin
description: 从研究者提供的真实科研材料出发，识别流程中被卡住的具体环节，设计并产出可在 DeepSeek Harness（DSH）中反复使用、可逐字核对的科研插件（Skill/Agent/工作台），并生成证据映射。当需要把"改进自己的科研流程"沉淀为插件、且要求每个结论都能回到原材料核对时使用。
version: 1.0.0
---

# 科研工作流插件（Skill）

## 1. 角色与何时使用

本 Skill 的任务：研究者给出真实材料（论文、数据表、笔记、史料、访谈记录等）与一个被卡住的环节时，帮助把改进方案做成可在 DSH 中反复使用的插件，并让每个结论都能回到原材料逐字核对。

适用：文献/史料整理、实验数据清洗与分析、综述写作中的数值引用溯源、重复性人工操作等。不适用：一次性脚本、没有真实材料的空想设计。

## 2. 输入契约

- 运行时固定输入目录为 `/input/`，至少含 `case.json` 与 `task.md`；其余材料（`materials/`、`*.md`、`*.txt`、`*.csv`、`*.json` 等）会被自动扫描识别，不假设固定文件名或键名。
- `case.json` 若含 `output_contract`（或 `contract`/`output_schema`），必须原样回填其全部键：缺值给 `null`/`[]`，不改名、不删除未知键。
- 文本统一按 `utf-8-sig` 读取并容错（BOM、坏编码、坏 JSON 降级不崩溃）；单文件超过 2MB 跳过并记入 `degradations`。
- 工作目录缺省 `/app/work`，产物目录缺省 `/app/output/`。

## 3. 输出契约

必须产出 `/app/output/result.json`，至少包含：

- `case_id`（取自 `case.json` 的 `id`/`case_id`/`challenge_id`，否则从 `task.md` 提取，仍无则 `unknown`）
- 题目 `output_contract` 的全部字段（原样回填）
- `status` ∈ {`ok`, `partial`, `insufficient_evidence`, `input_error`}
- `sources`、`uncertainty`、`change_log`、`errors`、`degradations`、`limitations`、`pending_human`、`runtime`
- 分析字段 `research_problem`、`plugin_design`、`capability`、`reliability`、`real_use`

主产物（可打开、可编辑、可复现）：`result.json`、`evidence_map.json`、`plugin/SKILL.md`、`plugin/scripts/run.py`、`plugin/README.md`。`evidence_map.json` 中每项证据含 `locator`（如 `materials/paper.md#L12`）与逐字 `quote`。

`status` 必须诚实：材料不足就 `insufficient_evidence`，绝不编造数值、结论、DOI、引用或使用证据；无法证明"真实使用/实际改善"时 `real_use` 填 `not_reported` 并写入 `pending_human`。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

| 步骤 | 输入 | 输出 | 时间预算 |
|---|---|---|---|
| 0 骨架落盘 | `/input` | 合法 `result.json` 骨架 | ≤180 秒，前 3 分钟必须完成 |
| 1 材料清点 | 扫描到的文件 | `sources`、`degradations` | ≤60 秒 |
| 2 证据抽取 | 材料文本 | `evidence_map.json`（locator+quote） | ≤180 秒 |
| 3 瓶颈与方案 | 证据 | `research_problem`、`plugin_design` | ≤240 秒 |
| 4 插件草稿 | 分析结果 | `plugin/*` 文件 | ≤180 秒 |
| 5 自检与收尾 | 全部产物 | 最终 `result.json` | ≤60 秒 |

关键规则：

- 前 3 分钟内先运行 `python3 -B scripts/main.py --input /input --output /app/output --work /app/work` 落盘一版合法 `result.json`（`status=partial`）。此后任何中途异常都不会留下空产物。
- 之后只做增量改进：每一步把新发现写回对应字段并追加 `change_log`，不推倒重来。
- 64 次请求按上表分配；请求或时间耗尽时，立即以当前产物收尾，并把未完成项写入 `uncertainty`/`pending_human`，不得为凑完整而编造。

## 5. 自检清单（交付前逐条勾选）

- [ ] `result.json` 存在且是合法 JSON，含 `case_id` 与 `status`
- [ ] `output_contract` 全部键已回填，无改名、无删除
- [ ] 每个关键结论/数值都有 `locator` + 逐字 `quote`
- [ ] 冲突未隐藏：同一指标两个来源不一致时都记录并标 `source_conflict`
- [ ] 无虚构 DOI/数值/引用/使用证据；缺失标 `not_reported` 或 `pending_human`
- [ ] `status` 与证据匹配（材料不足=insufficient_evidence），未编造
- [ ] 插件草稿存在且可打开：`plugin/SKILL.md` 有 frontmatter，`plugin/scripts/run.py` 仅标准库且可运行
- [ ] 空输入、坏 JSON、缺 `case.json` 三种情形均退出码 0 且写合法结果
- [ ] 重复运行结果一致（分析部分确定性）

## 6. 降级策略

- 缺 `/input`、缺 `case.json`、缺 `task.md`：`status=input_error` 或 `insufficient_evidence`，在 `errors`/`pending_human` 说明缺口，进程仍以退出码 0 收尾。
- 缺材料或材料不可读：跳过该文件、记入 `degradations`，继续处理其余材料。
- 缺软件（如无法解析某格式）：在 `limitations` 中如实标注，绝不假装解析成功。
- 无法证明"真实使用/实际改善"：`real_use` 填 `not_reported` 并写入 `pending_human`，不得虚构使用证据或评测分数。
- 脚本调用一律用相对路径 `scripts/main.py`（在 skill 根目录下运行），不写死绝对路径。
