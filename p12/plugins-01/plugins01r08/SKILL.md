---
name: research-workflow-improver
description: 把研究者材料中描述的一项科研工作流卡点，沉淀为可复核、可复现的改进方案与可在 DeepSeek Harness 复用的插件规格；从原始材料逐字抽取证据并回填结果契约。当需要针对自己的科研流程提出改进、设计可复用插件、并让评委能回到原材料核对证据时使用。
version: 1.0.0
---

# research-workflow-improver

## 1. 角色与何时使用

本 Skill 的产出是一份"改进方案 + 插件规格"，而不是泛泛的聊天建议。适用场景：给定一位研究者自己的材料（课题说明、原做法记录、访谈/日志/论文片段等），需要指出其工作流中"哪里会漏证据、引入错误或耗费人工"，并把它改成可在 DeepSeek Harness（DSH）重复使用的插件。

不适用：材料里根本没有研究工作流信息；只需要一段口头回答、不需要可核对的产物。

## 2. 输入契约

运行时输入固定在 `/input/`，**不假设文件名和键名**，全部靠脚本扫描发现：

- `/input/task.md`：题面与评分维度（通常存在，但缺失不影响运行）。
- `/input/case.json`：案例元信息，可能含 `case_id`、`title`、`output_contract`、材料路径等；结构未知，逐字段容错。
- `/input/materials/` 及其余任意子目录：`*.md / *.txt / *.json / *.csv / *.tsv / *.yaml / *.log` 等文本材料。

约定：文本按 `utf-8-sig → utf-8 → gb18030 → latin-1` 顺序解码；坏 JSON 降级为纯文本；单文件超过 2MB 跳过并记入 `degradations`；空输入目录不崩溃，产出 `insufficient_evidence`。

产物写入 `/app/output/`；中间状态写入 `/app/work/`。脚本默认参数即 `/input`、`/app/output`、`/app/work`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层至少含：

- `case_id`（材料缺失时为 `null`）。
- 题目 `output_contract` 的**全部字段**：字段名原样回填，缺值给 `null`/`[]`，不改名、不删未知键；同时保留一个 `output_contract` 对象作镜像。
- `status`：`ok | partial | insufficient_evidence | input_error`，必须诚实。
- `sources`：关键结论的证据映射，每项 `{locator, quote, claim}`，`quote` 为逐字片段。
- `uncertainty`：不确定项与影响范围。
- `change_log`：按时间顺序的运行/修改记录。

另含 `pending_human`、`errors`、`degradations`、`runtime` 辅助字段，便于复盘。

其余主产物（`workflow_analysis.md`、`plugin_design.md`、`evidence_map.json`、`selfcheck.md`）由脚本生成，路径写入 `result.json.deliverables`。任何中途异常都不得留下半截文件：脚本先落盘合法骨架，再增量完善。

## 4. 执行流程（总预算 900 秒 / ≤64 次模型请求）

| 阶段 | 时间窗 | 动作 | 输入 → 输出 |
| --- | --- | --- | --- |
| 0 发现 | 0–30s | 读 `/input` 全部材料，确认 `case.json`/`task.md`/材料清单 | 材料 → 心智清单 |
| 1 落盘骨架 | 30–180s | 跑 `scripts/main.py discover`、`scripts/main.py analyze` | 材料 → `result.json`(status=partial) + `/app/work/analysis.json` 骨架 |
| 2 分析 | 180–600s | 逐字核对材料，手工补全 `analysis.json` 的语义字段（每条带 locator+quote）；模型请求主要花在这里 | 材料 + 骨架 → 补全的 `analysis.json` |
| 3 渲染 | 600–840s | 跑 `scripts/main.py render`、`scripts/main.py check` | `analysis.json` → 四个终产物 + 终版 `result.json` |
| 4 收尾 | 840–900s | 核对 `change_log`、`status` 诚实性，清理不一致 | 产物 → 定稿 |

**硬性约束：第 3 分钟前，`/app/output/result.json` 必须存在且是合法 JSON（哪怕是 `partial`）。之后只做增量改进，绝不从头重写。**

模型请求预算分配建议：阶段 2 每次补全/复核一个字段，避免一次铺开；证据不足就写 `not_reported` 或 `pending_human`，禁止脑补数值、引用或 DOI。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] **真实困难**：`workflow_analysis.md` 写清了研究背景、原做法、卡点，且每条结论带逐字证据（科研问题 15 分）。
- [ ] **开发理由**：`plugin_design.md` 说明哪一步值得改进、为什么选插件/工作台这种形式（开发理由 15 分）。
- [ ] **新增能力**：插件规格包含触发条件、输入契约、处理步骤、输出契约，可被 DSH 安装并复现操作（新增能力 15 分）。
- [ ] **结果可靠**：`evidence_map.json` 中每项结论有 `locator + quote`；换一份适用材料脚本仍能跑通（结果可靠 15 分）。
- [ ] **实际使用**：材料若含"已使用/前后对比/节省时间"证据，如实提取进 `actual_use`；若没有，`status` 不得为 `ok` 且写明缺什么（实际使用 20 分）。
- [ ] **实际改善**：改进带来的质量/错误/工作量变化有可核对依据，计入复核成本后结论仍成立；无依据就标 `uncertainty`（实际改善 20 分）。
- [ ] **产物合法**：`result.json` 可解析、含 `case_id`+契约字段+`status/sources/uncertainty/change_log`；`selfcheck.md` 全绿。
- [ ] **可复现**：同一输入跑两次，核心产物内容一致（脚本确定性排序、无随机性；时间戳只出现在 `change_log` 与 `runtime` 元信息）。

## 6. 降级策略（缺数据/缺软件，禁止编造）

- 空输入 / 材料全不可读 → `status=input_error` 或 `insufficient_evidence`，`result.json` 仍合法、不抛异常；`sources` 为空，主产物以 `not_reported` 占位，`limitations` 说明原因。
- 缺 `output_contract` 字段 → 回填 `null`/`[]`，不改结构；缺软件（PDF 文本工具等）→ 记入 `degradations`，仅降级处理，不伪造解析结果。
- 材料与结论冲突 → 两处都记录并标 `source_conflict`，不擅自取舍。
- 无"实际使用"证据 → 如实标 `actual_use.present=false` 并列出缺失证据，绝不虚构运行记录或收益数字。

## 7. 脚本调用（相对路径，标准库）

```bash
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py analyze  --input /input --work /app/work --output /app/output
python3 -B scripts/main.py render   --work /app/work --output /app/output
python3 -B scripts/main.py check    --output /app/output --work /app/work
python3 -B scripts/check.py         --output /app/output
```

`main.py run` 为一次性确定性路径（发现→分析→渲染→自检）；`check.py` 为独立复核入口。脚本只用 Python 标准库。
