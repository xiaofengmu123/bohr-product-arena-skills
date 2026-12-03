---
name: research-collab-plugin
description: 为课题组科研协作环节生成可在 DeepSeek Harness 中安装、启用并完成核心任务的协作插件，并产出带证据溯源与评分维度映射的结果包。当需要把"两人配合但实际做起来不顺畅"的环节（文献筛选分歧、图表裁剪核对、材料交接续作等）沉淀为可交接、可复核、可复跑的 DSH 插件时使用。
version: 1.0.0
---

# 科研协作插件生成 Skill

## 1. 角色与何时使用

- 角色：把输入的协作案例材料，转成一个可安装、可复测的 DSH 协作插件，并写出可复核的结果包。
- 何时使用：`/input/` 下有 `case.json` 与 `task.md`，描述一个课题组内双方需要配合、实际又不顺畅的环节（如两人筛文献意见不一致、审稿核对图 2B 裁剪位置、一方改数据/方法后另一方接续）。
- 不适用：一次性脚本、无协作方的纯个人任务、没有可交接产物的纯问答。

## 2. 输入契约

- 运行时原始输入固定在 `/input/`：`case.json`（案例描述，可能含 `parties` / `friction` / `handoff_artifact` / `output_contract` 等字段）与 `task.md`（题目与评分规则）。
- 产物写入 `/app/output/`，中间文件写入 `/app/work/`；脚本缺省参数即指向这三个目录。
- 不假设固定文件名/键名：扫描 `/input` 目录，识别 `case*.json`、`task*.md`、`materials/` 下的材料。
- 文本一律按 `utf-8-sig` 读取并容错（BOM、坏编码、坏 JSON 均降级记录到 `degradations`，不崩溃）；单文件超过 2MB 跳过并记录。
- 若 `case.json` 提供 `output_contract`，其全部键必须原样回填进 `result.json`：不改名、不删未知键，缺值给 `null`/`[]`。

## 3. 输出契约

`/app/output/result.json`（必产）至少包含：

| 字段 | 说明 |
| --- | --- |
| `case_id` | 来自 `case.json` 的 `case_id`/`challenge_id`/`id`，或 `task.md` 中的 `challenge_id` |
| `status` | `ok \| partial \| insufficient_evidence \| input_error`，如实标注 |
| `title` / `pattern` / `parties` / `handoff_artifact` / `friction` | 归一化后的案例要素 |
| `plugin` / `deliverables` | 生成的插件元信息与产物路径（绝对路径） |
| `scoring` | 按题目 4 个评分维度（真实困难、开发理由、新增能力、结果可靠、实际使用、实际改善）逐项给证据与状态 |
| `sources` | 证据溯源：每条带 `locator` + 逐字 `quote` |
| `uncertainty` / `pending_human` / `errors` / `degradations` | 不确定项、待人工补充、错误、降级 |
| `change_log` | 带时间戳的增量改进记录 |
| `runtime` | 起止时间、耗时、Python 版本 |

配套产物（写入 `/app/output/`）：`plugin/`（可安装的 DSH 插件：`SKILL.md` + `config.json` + `scripts/main.py` + `sample/` 脱敏样例）、`README.md`、`plugin_design.md`（评分维度映射）、`evidence_map.json`。

## 4. 执行流程（总预算 900 秒、≤64 次模型请求）

**Step 0｜先落盘骨架（前 3 分钟内必须完成，1 次请求）**
运行 `python scripts/main.py --skeleton-only --input /input --output /app/output`。
输入：`/input`；输出：`/app/output/result.json`（`status=partial` 的最小合法骨架）。
目的：任何后续异常都不留空产物。

**Step 1｜确定性分析与生成（脚本完成，不占模型请求）**
运行 `python scripts/main.py --input /input --output /app/output --work /app/work`。
脚本完成：材料发现、容错解析、证据抽取、模式识别（screening / figure / handoff）、插件与样例生成、样例自检、`result.json` 落盘。

**Step 2｜人工复核脚本产物（约 5 分钟，≤20 次请求）**
阅读 `result.json` 与 `plugin_design.md`，核对 `pattern`/`parties`/`friction` 是否贴合案例；不一致则直接修改产物或回填案例缺失字段，保持证据映射同步。不虚构数据。

**Step 3｜增量改进与最终落盘（剩余时间，≤43 次请求）**
- 若案例缺"实际合作者批注/修订记录/共同产物"，保持 `scoring.actual_use` 与 `scoring.actual_improvement` 为 `pending`，写入 `pending_human`，不编造。
- 补充 `README.md` 中与实际交接方式相关的说明（先文件交接、或共享服务）。
- 每一步改动都追加一条 `change_log` 记录（含时间戳与内容摘要），只做增量、不覆盖已写结论。

**Step 4｜自检（收尾）**
按第 5 节清单逐项核对，确认 `result.json` 字段齐全、插件样例可复跑，再结束。

## 5. 自检清单（对应评分维度）

- [ ] `result.json` 可被 `json.load` 解析，含 `case_id` 与 `status`，且 `status` 与材料实况一致。
- [ ] 题目 `output_contract` 的全部键已原样回填；缺失键为 `null`/`[]`，未改名/删键。
- [ ] 每个关键结论都有 `sources` 中的 `locator`+逐字 `quote` 支撑；冲突信息两方都记录并标 `source_conflict`。
- [ ] 真实困难、开发理由、新增能力、结果可靠均有证据；实际使用/实际改善无佐证时标 `pending`，不伪造。
- [ ] 插件样例可复跑：`python plugin/scripts/main.py --config plugin/config.json` 退出码 0，输出合法 JSON。
- [ ] 空输入、坏 JSON、缺参数三种情况均已验证：退出码 0，写合法结果，不抛异常。
- [ ] 重复运行同一输入，分析结论一致（时间戳仅存在于 `change_log`/`runtime`）。
- [ ] 所有产物路径存在；SVG/JSON/MD 格式合法；README 写明 DSH 版本、依赖、安装调用与交接方式。

## 6. 降级策略

- 缺数据/缺材料：`status=insufficient_evidence`，`pending_human` 列出缺口，不生成样例填充、不编造结论。
- 缺软件/依赖：脚本只用标准库；若运行环境缺失 `plugin_gen` 等模块，记录到 `errors`，仍写最小合法结果。
- 坏 JSON/坏编码：捕获到 `degradations`，继续处理其余材料。
- 实际使用证据缺失：`scoring.actual_use`/`actual_improvement` 标 `pending`，样例数据显式标注为"脱敏示例"，不冒充真实协作产物。
- 写盘失败：降级到最小合法产物，进程退出码保持 0（能写骨架则写骨架）。

## 7. 脚本调用（相对路径）

- `python scripts/main.py --help`：查看参数。
- `python scripts/main.py [--skeleton-only] --input /input --output /app/output --work /app/work`：主流程。
- 依赖 `scripts/plugin_gen.py`（同目录，无需安装第三方包）。
