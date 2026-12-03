---
name: research-collab-plugin
description: 为「科研协作插件」类题目设计并产出可安装运行的 DSH 协作插件：发现 /input 中多位成员留下的材料、按共同标识合并、只列出分歧、生成可核对的共同产物与 result.json。当题目要求改进课题组协作流程（如多人筛文献、配图与原图核对、多成员记录合并）时使用。
version: 1.0.0
---

# 科研协作插件 Skill

## 1. 角色与何时使用

本 Skill 用于解决「多个科研协作者在某一步配合不畅」的插件开发题。典型场景：

- **文献筛选**：两位成员独立筛同一批文献，插件按文献编号合并两份结果，只列出意见不同的文章，并排展示摘要与理由，讨论后记录最终决定。
- **配图核对**：制图者把每幅小图关联原图与裁剪区域，合作者并排核对、直接标注疑问。
- **通用记录合并**：按共同标识合并多成员记录，字段级冲突显式标注。

**使用时机**：当 /input 中出现多人贡献、需要「对齐/核对/衔接」时使用本 Skill。不适用于一次性脚本或纯问答。

## 2. 输入契约

- 运行时输入固定位于 `/input/`，优先识别 `case.json` 与 `task.md`；同时扫描 `materials/`、`*.md`、`*.json`、`*.csv`、图片等其他材料，**不假设固定文件名**。
- 文本以 `utf-8-sig` 读取，容忍 BOM、坏编码、坏 JSON；单文件 >2MB 跳过并记入 degradations。
- `case.json` 若带 `output_contract`，必须**原样回填全部键**（缺值给 `null`/`[]`，不改名、不删未知键）。本题 challenge.json 未定义 output_contract，因此采用本文件第 3 节默认契约。
- 产物统一写到 `/app/output/`，工作目录 `/app/work/`。

## 3. 输出契约

必须产出 `/app/output/result.json`，至少包含：

- `case_id`（从 case.id / challenge_id / 目录名推断）
- `status`：`ok | partial | insufficient_evidence | input_error`
- 默认契约字段（对应评分维度）：
  - `scenario`：识别出的协作场景
  - `problem`：科研问题与插件价值（真实困难、开发理由）
  - `plugin`：解决问题的能力（新增能力、结果可靠）
  - `usage`：真实使用与科研收益（实际使用、实际改善）
  - `deliverables` / `evidence_map` / `sources` / `uncertainty` / `change_log`
  - `errors` / `degradations` / `pending_human` / `runtime`

其它交付物：`merged_records.csv`、`disagreements.md`、`figure_map.md`、`evidence_map.json`、`report.md`、`plugin/SKILL.md`、`README.md`（按场景取舍）。

## 4. 执行流程

总预算：**900 秒、64 次模型请求**。前 3 分钟内必须先落盘一版合法 result.json 骨架，之后只做增量改进，禁止推倒重来。

| 步骤 | 动作 | 输入 | 输出 | 时间 |
|---|---|---|---|---|
| 1 | 骨架落盘（脚本自动） | /input | 合法 `result.json`（status/sources/errors 已填） | ≤3 分钟 |
| 2 | 场景识别 + 对账 | /input | `merged_records.csv` / `disagreements.md` 等 | 与步 1 合并 |
| 3 | 证据溯源 | 合并产物 | `evidence_map.json`（locator + 逐字 quote） | ~2 分钟 |
| 4 | 写报告与插件 | 对账结果 | `report.md`、`plugin/SKILL.md` | ~4 分钟 |
| 5 | 增量修订 | 全部产物 | 复核缺口、补 reason/最终决定/README | 剩余时间 |
| 6 | 自检 | 全部产物 | 通过清单后定稿 | ~2 分钟 |

具体命令（脚本路径为相对路径，从 SKILL 包根目录执行）：

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
# 仅刷新 result.json 元数据（不重算分析）：
python3 -B scripts/main.py --input /input --output /app/output --refresh
```

步 1 若需单跑骨架：`python3 -B scripts/main.py --skeleton --input /input --output /app/output`。

每步结束都应把关键动作追加进 `result.json.change_log`；模型请求只用于「读材料、判分歧、补结论、写报告」，不重复机械合并。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] `result.json` 存在且可被 `json.load` 解析；`case_id` 非空，`status` 合法。
- [ ] `output_contract`（若存在）全部键已回填；缺值未删除未知键。
- [ ] 每条关键结论/数值都有 `evidence_map` 项（locator + 逐字 quote），冲突项标 `source_conflict`。
- [ ] 科研问题可复核：能指出「共同研究什么、哪一步配合不畅、有何影响」（评分：真实困难）。
- [ ] 插件价值可复核：说明了接入 DSH 的具体协作操作（评分：开发理由）。
- [ ] 另一位成员能接着使用/核对/补充前一位的产物（评分：新增能力）。
- [ ] 换一份材料或修订一次仍能走通；确定性合并、冲突不隐藏（评分：结果可靠）。
- [ ] `usage` 如实区分「实际使用/实际改善」与 `not_reported`，未模拟合作者（评分：真实使用与收益；模拟得 0 分）。
- [ ] 空目录、坏 JSON、缺输入三种情况跑过：退出码 0，写出合法 result.json。
- [ ] `README.md` 写明 DSH 版本、依赖（仅标准库）、安装与调用、材料交接、如何跑样例与核对结果。

## 6. 降级策略

- **缺数据**：材料不足时 `status=insufficient_evidence`，`pending_human` 列出缺口，**绝不编造**结论、引用、DOI、数值或分数。
- **缺软件/依赖**：脚本只用 Python 标准库；若某格式无法解析，记录到 `degradations` 并继续处理其余材料。
- **写盘失败**：降级到最小合法 result.json（先写骨架再分析），进程不崩溃。
- **缺实际合作者证据**：`usage` 标 `not_reported`，不把样例当实际使用。
- **未知 output_contract**：采用第 3 节默认契约并在 `pending_human` 注明。
- **重复运行**：同一输入两次运行的合并结果一致（固定排序、确定性 ID）；`change_log`/`runtime` 记录本次运行时间，属预期差异。

## 7. 边界

一个 Skill 只解决「协作对齐/核对」这一类任务，不做通用大而全；没有真实材料就输出「材料不足」，不用示例填充。
