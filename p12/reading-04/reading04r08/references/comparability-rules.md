# 六轴可比性、冲突归因与降级规则（说得清 / 查得回）

本文件规定多文档比较中“先对齐、后综合”的判定口径、冲突归因顺序与不可合并清单。`scripts/main.py assemble` 按此确定性执行。

## 1. 六轴前置检验（organizer revision v2）

定量综合之前，必须先对 `task / metric / units / material / pollutant / budget` 六轴逐轴检验：

| 轴 | 定义 | 来源字段 | 差异归因 |
|---|---|---|---|
| task | 研究任务/目标是否同一 | dataset, method | 任务/方法差异 |
| metric | 评价指标口径是否同一 | metric | 评价口径差异 |
| units | 数值单位是否同一或可换算 | metric, conclusion | 评价口径差异 |
| material | 材料/研究对象是否同一 | object | 样本/材料差异 |
| pollutant | 污染物是否同一 | object | 样本/材料差异 |
| budget | 预算/规模量级是否同一 | condition | 条件/预算差异 |

- 两文档在某轴上都报告且取值不同 → 该轴 `noncomparable`；任一轴不可比 → 该文档对 `noncomparable`。
- 都报告且相同 → 可比；都未报告 → `unknown`（不构成阻碍，但综合时提示口径缺口）。
- **顺序约束**：先字段级对齐（7 字段），再条件级对齐（6 轴）；检验通过后才允许定量综合。

## 2. 可比子集

- 可比对通过并查集形成“可比子集”；综合结论只在可比子集内给出。
- 不可比对、不可比条件、未报告条件一律保留，不把不同数据集、不同染料或不同条件混算。

## 3. 结论一致性与冲突归因

| 判定 | 条件 |
|---|---|
| 一致 | 可比子集内结论方向与关键数值（含单位）一致 |
| 部分一致 | 部分文档一致、部分不一致；或方向一致但强度差异需说明 |
| 冲突 | 可比条件下方向相反，或数值差超出合理波动 |
| insufficient_evidence | 结论未报告或证据不足以判断 |

归因顺序（先轴后隐藏变量）：

1. metric / units 不同 → 评价口径差异；
2. task / method 不同 → 任务/方法差异；
3. material / pollutant 不同 → 样本/材料差异；
4. budget / condition 不同 → 条件/预算差异。

六轴均已对齐但结论仍冲突 → 判定 `unexplained_conflict`，写入 `pending_human`，提示可能来自样本构成、实现细节、统计口径等隐藏变量，不强行归因。

## 4. 可核验性（查得回）

- 每个取值与每条差异结论都必须回到原文：`source_document_id` + `paragraph_id` + `locator` + 逐字 `quote`。
- 冲突双方原文都记录并标 `source_conflict`，不静默择一。
- 从 `/app/work/evidence_map.json`（单元格 → 来源定位倒排索引）抽样核对；差异明细在 `/app/output/comparability.json`。

## 5. 不可合并清单

以下情况**不得**跨文档合并或定量综合，保留为不可比并说明原因：

- 数据集版本或样本构成不同；
- 评价口径或单位不可换算；
- 材料 / 污染物 / 染料不同；
- 任务目标不同或预算 / 规模量级不同；
- 同一论文多版本且无法确定对应关系（按 `source_document_id` 区分，重复 id 记入 degradations）。

## 6. 降级策略（不编造）

- 缺工作单或语料 → `insufficient_evidence`，缺口写入 `uncertainty.not_reported`。
- 坏 JSON / 坏编码 → `input_error`，记 `errors`/`degradations`，继续处理其余材料；单文件 >2MB 跳过并记录。
- 加密 PDF、无文字层扫描件、图片型表格、乱码字体 → 分别标 `limitations`（`encrypted`/`scanned`/`image_table`/`garbled_font`）与人工接管位置。
- 缺软件（如 OCR 不可用）→ 标 `missing_software`，改用可用文本部分，诚实降级为 `partial`。
- 写盘失败 → 降级为最小合法产物（至少 `case_id + status + limitations`），进程不崩溃；骨架在阶段 0 已落盘，异常只做增量标注。

## 7. 复现性

- 脚本只依赖 Python 标准库，无随机成分；同一输入两次运行结果一致。
- `comparison_matrix.csv` 可编辑、可复算、可增量追加新论文而不必重做全表；字段字典独立为 `field_dictionary.json`，供他人复用。
