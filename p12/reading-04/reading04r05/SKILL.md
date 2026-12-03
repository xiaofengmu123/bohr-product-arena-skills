---
name: sci-multidoc-compare
description: 多文档比较与整合 Skill：把同一研究问题下的多篇论文统一到共同字段（对象/数据/方法/条件/指标/结论/局限），逐格溯源到 source_document_id+paragraph_id+逐字 quote；定量综合前先过可比性闸门（task/metric/units/material/pollutant/budget），不跨数据集或染料池化。适用于科研阅读题中的多论文对比、方法矩阵、结论冲突解释与跨文档证据整合。
version: 2.0.0
---

# sci-multidoc-compare：多文档比较与整合

## 1. 角色与何时使用
本 Skill 把一个多文档比较任务收敛成"可逐格对照、可回原文、可复算"的比较矩阵与综合结论。核心不是逐篇写摘要，而是**先定共同字段字典，再逐篇抽取贴证据，再做可比性与一致性判定**。

适用：同一研究问题下 ≥2 篇论文/报告的对比表、方法矩阵、结论一致性判断、冲突解释、跨文档证据卡片、主题整合报告。
不适用：单篇文献问答（无需跨文档对齐）；需要对图表科学含义做语义理解的推理（本 Skill 只保证字段口径、证据定位与可比性判定，结论判断由 Agent 依据原文完成）。

## 2. 输入契约
- 运行时输入目录固定 `/input/`，可能含：`case.json`（case_id 与 output_contract，可能缺失）、`task.md`（任务说明）、`comparison-workorder.json`（比较工作单，组织方修订版 v2，含目标字段与文档清单，其 output_contract 优先）、语料 PDF（按 `%PDF-` 魔数识别）与图片（PNG/JPEG 魔数），可能在子目录。
- 先扫描 `/input`，不假设固定文件名/键名；`output_contract` 缺省为 `{"answer": null}`；未知键不删不改名。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。
- 单文件 >2MB 跳过并记入 `degradations`。

## 3. 输出契约
- 硬性必需 `/app/output/result.json`，顶层包含：
  - `case_id`（字符串）、`status`（`ok | partial | insufficient_evidence | input_error`）；
  - `output_contract` 全部字段**原样平铺到顶层**（键名不变，缺值 `null`/`[]`，未知字段保留）；
  - 主产物 `comparison_matrix` 与 `synthesis`（§4），可加 `answer` 等 contract 字段；
  - `sources`：每项 `{source_document_id, paragraph_id, locator, quote, page?, type?}`；
  - `uncertainty`：`{not_reported:[], conflicts:[], low_confidence:[]}`；
  - `pending_human`、`change_log`（seq 单调递增）、`errors`、`degradations`、`limitations`、`runtime`。
- 可编辑副产物：`comparison_table.md`、`synthesis.md`、`evidence_cards.json`、`full_text.md`；`result.json` 为硬性必需。
- 关键数值/结论/单元格必须可回到逐字片段；冲突两项都记录并标 `source_conflict`，不静默择一。

## 4. 核心方法论：四个问题逐条闭环
### 4.1 对得齐（先建字段字典）
抽取前先建共同字段字典（见 `references/comparison-schema.md`），7 组：`object`（研究对象/系统）、`data`（数据来源/样本量/版本/划分）、`method`（模型/算法/基线）、`condition`（实验条件/环境）、`metric`（指标+单位+口径定义）、`conclusion`（结论方向与强度）、`limitation`（自述局限）。逐篇把原文表述映射到同一字段，**记录映射规则**（如把 "accuracy%" 归一到 "accuracy(%)"）。

### 4.2 填得准（值随口径）
每个单元格 = `value` + 随值记录的 `unit / dataset / metric 口径 / 对照设置` + 证据。不把不同单位、不同数据集、不同染料、不同指标的数值并排当作同类比较。

### 4.3 查得回（证据卡片）
每个取值/结论附证据卡片：`source_document_id`（工作单给定的文档 id）+ `paragraph_id`（原文段落/区块）+ `locator`（如 `p3.col2.b12`）+ 逐字 `quote`。差异结论同样附双方证据，他人可按记录复算与抽样核对。

### 4.4 说得清（可比性闸门 → 一致性 → 归因）
定量综合前先过 6 项可比性闸门：`task / metric / units / material / pollutant / budget` 必须一致；任一项不同即**不池化**，只在该维一致的可比子集内比较，其余标 `non_comparable`。结论判定三档：`consistent / partially_consistent / conflict`；冲突必须归因到 `sample / method / condition / metric` 四轴之一并给证据。

## 5. 执行流程（总预算 900 秒 / 64 请求 / 每响应 16384 token）
**强制：前 3 分钟内先落盘一版 result.json 骨架，之后只做增量改进，任何阶段不留空产物。**

| 阶段 | 时间窗 | 请求预算 | 输入 | 输出 |
|---|---|---|---|---|
| 0 骨架 | 0–3 min | ≤6 | /input 全量 | `bootstrap.py` 写骨架 + `manifest.json` |
| 1 字段字典+逐篇提取 | 3–12 min | ≤24 | PDF + 骨架 | 逐页提取、`full_text.md`、`evidence_cards.json` 初稿 |
| 2 对齐/闸门/综合 | 12–14.5 min | ≤34 | 初稿 + task.md | 填 `comparison_matrix`、`synthesis`、contract 字段 |
| 3 定稿 | 14.5–15 min | — | result.json | `verify.py` 自检并修正，最后落盘 |

- 阶段 0：读 case.json/workorder/task.md，运行 `python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work`。
- 阶段 1：用 Harness 的 pdf-text-tool 逐页提取文本（含 bbox），扫描件用 pdf-render-tool + ocr-tool，标 `source=ocr`；按工作单文档 id 建 `full_text.md`。
- 阶段 2：逐字段填值并回填证据；未报告写 `not_reported`，冲突写 `source_conflict`，低置信写 `low_confidence`。
- 阶段 3：`python3 -B scripts/verify.py --input /input --output /app/output/result.json`；非 0 则修复后重跑。
- 每次落盘前 `change_log` 追加一条（seq 递增）；字段字典与抽取顺序固定，重复运行结果一致。

## 6. 自检清单（交付前逐条勾选）
- [ ] result.json 存在且合法；含 case_id、status、全部 contract 字段（原样键名）、sources、uncertainty、pending_human、change_log。
- [ ] 共同字段字典已建，每篇论文都映射到同一字段定义（对得齐）。
- [ ] 每单元格 value+unit+dataset+metric 口径+证据齐全，无跨单位/跨数据集/跨染料池化（填得准）。
- [ ] 6 项可比性闸门逐项判定并记录，non_comparable 与 unreported 全部保留（说得清）。
- [ ] 结论判定三档明确，每条冲突归因到 sample/method/condition/metric 并附双方证据（说得清）。
- [ ] 每个取值/结论有 source_document_id+paragraph_id+locator+逐字 quote（查得回）。
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / low_confidence（完整性）。
- [ ] 未报告不编造；缺软件/缺数据写入 limitations 与 pending_human，不伪造运行记录（诚实性）。
- [ ] 空输入、坏 JSON、缺输入三种情况各降级为合法结果（异常处理）。
- [ ] 交付前 `bootstrap.py --help`、`verify.py --help`、`selftest.py` 各跑一遍退出码 0（运行稳定性）。

## 7. 降级策略
- 缺语料/缺工作单：`status=insufficient_evidence`，`uncertainty.not_reported` 列出全部 contract 字段缺口，不编造章节与数值。
- 坏 JSON/坏编码：捕获记入 `errors`/`degradations`，继续处理其余材料；无法解析输入规范时 `status=input_error`。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体：分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置，不猜测补齐。
- 缺软件（如 OCR 不可用）：标 `missing_software`，只用 pdf-text-tool 可用部分，诚实降级 `partial`。
- 写盘失败：降级为最小合法产物（至少 case_id + status + limitations），不崩溃。
- 任何中途异常不留空产物：骨架已落盘，异常只做增量标注。

## 8. 脚本调用（相对路径）
```bash
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
python3 -B scripts/verify.py   --input /input --output /app/output/result.json
python3 -B scripts/selftest.py
```
- 三者均只依赖 Python 标准库；`--input/--output/--work` 缺省分别指向 `/input`、`/app/output`、`/app/work`。
- `selftest.py` 用临时目录构造空输入/坏 JSON/缺输入/最小合法/契约不完整五种场景并断言退出码，不接触真实案例。
