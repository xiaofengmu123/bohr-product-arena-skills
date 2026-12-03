---
name: evidence-grounded-draft
description: 从科研材料中抽取带出处(locator)与逐字引文(quote)的证据，生成可核对证据表、证据映射与初稿，并输出 result.json。用于把"读材料→引用数值/结论→写初稿"这一易漏证据、易抄错、耗时的人工环节，沉淀为可复核、可重复的插件流程。
version: 1.0.0
---

# 证据驱动的科研材料 → 初稿 Skill

## 1. 角色与何时使用

本 Skill 让 Agent 承担一项具体科研操作：**只依据输入材料，抽取数值/结论事实，并让每个事实都能回到原文核对**，再据此写初稿。核心困难是综述/材料整理时"每次引用数值都要重新翻原文、易抄错单位或出处"。使用时机：

- 输入是 `/input/case.json` 与 `/input/task.md`，可能含 `/input/materials/` 等附件。
- 需要产出一份**可编辑初稿** + **证据表** + **证据映射**，且每个数值都能定位回原文。
- 不适用于：纯聊天问答、没有材料却要求编造成果（应返回材料不足）。

## 2. 输入契约

- 运行时固定输入目录 `/input`，至少读 `case.json` 与 `task.md`；其余材料（`materials/*.md`、`*.txt`、`*.json`、`*.csv` 等）自动发现，**不假设文件名/键名**。
- 若 `case.json` 含 `output_contract`，必须**原样回填全部键**；缺值给 `null`/`[]`，不改名、不删未知键。
- 文本按 `utf-8-sig` 优先读取，坏编码降级为 `gb18030`/`latin-1`/`replace`，坏 JSON 记录到 `errors` 后继续处理其余材料。
- 单文件大小上限 2MB，超限跳过并记入 `degradations`；PDF/docx/xlsx 等二进制不解析，记入 `degradations`，不得据此编造数值。
- 产物写入 `/app/output/`，中间产物写入 `/app/work/`。

## 3. 输出契约（必须全部满足）

`/app/output/result.json` 必须包含：

- `case_id`：来自 `case.json` 的 `case_id/id/armiId` 或 `task.md` 的 `challenge_id`，找不到写 `"unknown"` 并列入 `pending_human`。
- `status`：`ok | partial | insufficient_evidence | input_error`，如实判定。
- 题目 `output_contract` 的全部字段（若无则给 `{}`）。
- `deliverables`：产物相对路径列表（证据表、证据映射、初稿等）。
- `evidence_map`：每条 `{fact_id, source, locator, value, unit, kind, confidence, quote, key}`，`quote` 为逐字原文。
- `sources` / `source_conflicts` / `uncertainty` / `pending_human` / `limitations` / `errors` / `degradations` / `change_log` / `runtime`。

主产物（写到 `/app/output/`）：

- `evidence_table.csv`：可编辑证据表，列含 `fact_id/source/locator/value/unit/key/kind/confidence/quote`。
- `evidence_map.json`：同上结构化证据映射。
- `draft.md`：Agent 依据证据表写出的初稿，**每个数值/结论后用 `[fact_id]` 标注出处**。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

时间预算的硬约束：**前 3 分钟（≤180s）必须先落盘一版合法 `result.json` 骨架**，之后只做增量改进，任何中断都不留空产物。

| 步骤 | 时间 | 模型请求 | 输入 | 输出 | 动作 |
|---|---|---|---|---|---|
| 0 发现 | 0–30s | ≤2 | `/input/*` | 文件清单 | 读 `task.md`，运行 `scripts/main.py` |
| 1 骨架 | 30–180s | ≤3 | 抽取结果 | `result.json` 骨架+证据表 | 确认骨架已落盘、status 合法 |
| 2 初稿 | 180–540s | ≤40 | `evidence_table.csv`、`extraction_summary.json` | `draft.md` | 只依据证据表写初稿，引用 `[fact_id]` |
| 3 复核 | 540–840s | ≤15 | 全部产物 | 修订后的产物 | 逐条过自检清单，补 `limitations` |
| 4 定稿 | 840–900s | ≤5 | `result.json` | 最终 `result.json` | 运行 `scripts/finalize.py` 校验 |

Agent 阶段原则：确定性抽取全部交给脚本（不消耗模型请求）；模型请求只用于"读证据→写初稿→复核"。每个结论的 `value` 只能来自 `evidence_map` 的 `quote`，不得凭空生成数值。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] **真实困难明确**：初稿/结果说明了原做法卡在哪一步（引用需翻原文、易抄错单位/出处）——对应"科研问题与插件价值"。
- [ ] **证据可回原文**：每个关键数值都有 `locator + quote`，能指回 `/input` 材料——对应"插件解决问题的能力/结果可靠"。
- [ ] **换材料仍可用**：抽取逻辑不依赖特定文件名/键名，换一份材料仍能产出证据表——对应"结果可靠"。
- [ ] **冲突不隐藏**：同指标不同来源值不一致时，`source_conflicts` 有记录并标待核对——对应"结果可靠"。
- [ ] **不足如实标注**：二进制/超限/坏编码材料已记入 `degradations`/`errors`，`limitations` 不含编造——对应"真实使用与科研收益"。
- [ ] **契约完整**：`result.json` 含 `case_id`、`output_contract` 全部键、`status/sources/uncertainty/change_log`——对应"交付要求"。
- [ ] **可重复**：两次运行同一输入，抽取结果一致（确定性、无随机）——对应"插件开发协议"。

## 6. 降级策略（严禁编造）

- **缺材料/空目录**：status=`insufficient_evidence`，`pending_human` 列出缺口，退出码 0，不抛异常。
- **坏 JSON/坏编码**：记录到 `errors`/`degradations`，继续处理其余材料。
- **PDF/docx 等二进制**：`degradations` 注明"未解析、未据此生成数值"；若该材料是唯一依据，status 降为 `partial` 或 `insufficient_evidence`。
- **缺软件/缺参数**：`scripts/main.py` 与 `scripts/finalize.py` 仅用标准库；`--input/--output/--work` 缺省为 `/input`、`/app/output`、`/app/work`。
- **写盘失败**：脚本捕获异常，尽力写最小合法 `result.json`，不让进程崩溃。
- **证据不足**：绝不编造数值、引用、DOI；缺失写 `pending_human` 或 `not_reported`。

## 7. 脚本调用（相对路径，已确保可执行）

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
python3 -B scripts/finalize.py --input /input --output /app/output --work /app/work
```

`main.py` 负责确定性抽取并先落盘骨架；`finalize.py` 负责契约校验、状态判定与定稿。二者均可重复执行。
