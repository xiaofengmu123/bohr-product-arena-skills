---
name: sci-collab-plugin
description: 针对科研协作环节（双人筛选、审稿核对、材料接力等）生成可安装的 DSH 插件与可复核协作产物：读取 /input/case.json 与 task.md，先落盘 result.json 骨架，再产出插件包、artifact.md 与证据映射。当需要把"多位研究者接力完成同一研究步骤"沉淀为可复用插件时使用。
whenToUse: 输入目录含 case.json/task.md，且任务要求把某个科研协作环节做成 DSH 插件并写出 result.json 时。
version: 1.0.0
---

# 科研协作插件生成 Skill

## 1. 角色与何时使用

本 Skill 把一个需要多人配合的科研环节变成可安装的 DSH 插件包，并交付该环节这一次的协作产物与证据溯源。适用：双人独立筛选文献需合并分歧、合作者需核对图件/数据、材料需在成员之间交接接力。不适用：一次性脚本、纯问答、没有协作关系的单兵任务。

## 2. 输入契约

- 运行目录固定：输入在 `/input/`，产物写到 `/app/output/`，中间态放 `/app/work/`；脚本缺省即这三处，可用 `--input/--output/--work` 覆盖。
- 必读 `/input/case.json`（可能含 `case_id`、`output_contract`、内嵌材料）与 `/input/task.md`；`/input/materials/` 下的 `.md/.json/.csv/.tsv` 为协作材料。
- 不假设固定键名：`case_id` 可来自 `case_id/caseId/challenge_id/id`；`output_contract` 可来自 `output_contract/outputContract/output_schema/contract`。
- 读取一律 `utf-8-sig` 容错（BOM、坏编码、坏 JSON 降级）；单文件 >2MB 跳过并在 `degradations` 记录。

## 3. 输出契约

必须写出 `/app/output/result.json`，顶层含：

- `case_id`（字符串或 null）与 `status`（`ok | partial | insufficient_evidence | input_error`）
- 题目 `output_contract` 要求的全部字段原样回填：缺值给 `null`/`[]`，不改名、不删未知键；无契约时回填挑战交付三件套 `plugin_files / sample_and_usage_artifacts / readme`
- 追加 `outputs / sources / uncertainty / change_log / errors / degradations / runtime`

主产物（可打开、可编辑、可复现）：`plugin/SKILL.md`（DSH 插件包）、`artifact.md`（协作产物）、`evidence_map.json`（证据映射）、`plugin/README.md`。

## 4. 执行流程（总预算 900 秒、≤64 次模型请求）

时间从进入 Skill 起算；脚本步骤确定性执行，模型只做需要判断的事。

1. **第 0–3 分钟（必须先完成）**：运行
   `python3 -B scripts/main.py --input /input --output /app/output --work /app/work --skeleton-only`，
   立即落盘合法 `result.json`（`status=partial`，契约字段为 null/[]，`change_log` 记录 `skeleton_written`）。此后只做增量改进。若该步失败，手工写最小骨架（`case_id`+`status`+空 `sources/uncertainty/change_log`）。
2. **第 3–9 分钟**：读 `case.json`/`task.md`/材料，确认协作模式（筛选合并 / 图件核对 / 材料交接，见 `references/patterns.md`）；运行完整
   `python3 -B scripts/main.py --input /input --output /app/output --work /app/work` 生成插件包、`input_normalized.json` 与证据映射。
3. **第 9–13 分钟**：模型补齐判断部分——修正 `plugin/input_normalized.json` 的解析错误、补全插件 `plugin/SKILL.md` 里的规则、把 `artifact.md` 的结论逐条挂到材料的逐字片段（locator + quote）。
4. **第 13–15 分钟**：运行 `python3 -B scripts/main.py --input /input --output /app/output --finalize` 重跑插件并收敛；对照 `references/checklist.md` 自检，把 `status` 收敛为 `ok`（材料不足则 `insufficient_evidence`）。

每步输入输出：步骤 1 输入 `/input/*`，输出 `result.json` 骨架；步骤 2 输入骨架+材料，输出 `plugin/`、`artifact.md`、`evidence_map.json`；步骤 3 输入上述产物，输出修订后的同一批文件；步骤 4 输入修订产物，输出最终 `result.json`。

## 5. 自检清单（对照评分维度，逐条勾选）

- [ ] `result.json` 含 `case_id`、`status`、契约字段、`sources/uncertainty/change_log`（真实困难可溯源）
- [ ] `plugin/SKILL.md` frontmatter 有 kebab-case `name` + `description`，可被 DSH 加载（开发理由）
- [ ] 另一位研究者仅凭 `artifact.md` + 原材料即可接着做，关键结论有 locator+quote（新增能力/结果可靠）
- [ ] 无虚构 DOI/数值/评测分数，缺失标 `pending_human`/`not_reported`（结果可靠）
- [ ] 空目录/坏 JSON/缺参数三种情况退出码 0 且 `status` 诚实（健壮性）
- [ ] 同一输入两次运行结果一致（确定性）

## 6. 降级策略

- 缺材料/缺软件：`status` 用 `partial`/`insufficient_evidence`，`uncertainty` 说明缺什么；禁止编造数据、结论、DOI、引用、评测分数或运行结果。
- 坏 JSON/坏编码：记录到 `errors`/`degradations`，继续处理其余材料。
- 写盘失败：降级为最小合法 `result.json`（`case_id`+`status`+空数组），进程退出码 0。
- 契约缺字段：回填 `null`/`[]`，不猜值。
- 实际合作者不可用："真实使用"证据留空并如实标注，不模拟签名、批注或修订记录。

## 7. 脚本调用（相对路径）

- `scripts/main.py`：主流程、骨架先落盘、证据映射、插件生成与收敛。
- `scripts/io_utils.py`：安全读取、契约回填、逐字引用。
- `scripts/plugin_scaffold.py`：按模式生成插件包。

自检：`python3 -B scripts/main.py --help` 应退出码 0；`python3 -B scripts/main.py --input /input --output /app/output` 幂等。脚本只依赖 Python 标准库。
