---
name: sci-reproduction-verify
description: 科研论文复现与方法验证 Skill：把“材料定位—环境配置—参数复原—代码运行—结果比较—差异归因—复现结论”七环节沉淀为可复核工作流，逐项落盘结构化中间产物（plan.json / parameter_table.json / environment_snapshot.json / comparison_table.json / attribution.json / evidence_map.json），每条关键结论以 locator+quote 溯源，差异按环境/数据/实现/描述不足/评价脚本五类归因，容差事前声明。当需要复现论文、对齐超参与指标、核对容差并交付可复核复现报告时使用。
version: 1.0.0
---

# 论文复现与方法验证

## 1. 角色与何时使用

本 Skill 把“复现一篇论文并说清对得上/对不上”沉淀为可复用、可复核的确定性流程。适用：论文复现、参数/代码/指标验算、差异归因、复现报告生成。不适用：不需要回到原文证据的泛化问答、纯粹的一键式代码打包、没有材料可核对的凭空评估。判断是否做对只看四件事：**找得齐**（材料/版本/许可证被定位或显式登记为缺失）、**跑得对**（环境与参数按论文复原而非仓库默认值）、**对得上**（结果偏差落在事前声明的容差内）、**讲得清**（差异落到具体原因且他人可独立复核）。

## 2. 输入契约

- 运行时输入固定为 `/input/case.json`（含 `case_id` 与 `output_contract`）与 `/input/task.md`（本次案例任务说明）；论文、代码、数据、日志等材料也在 `/input/` 下，可能在子目录。
- 不假设固定文件名或键名：先扫描 `/input` 递归发现文件，PDF 按魔数 `%PDF-` 识别；文本按 `utf-8-sig` 优先容错读取，坏编码降级，单文件超过 2MB 跳过并记 `degradations`。
- `case.json` 可能缺 `output_contract`：缺省契约字段为 `answer`（复现结论）、`evidence_records`、`unreported`；所有未知键不删除、不改名。
- 工作目录 `/app/work`（临时）；最终产物写 `/app/output/`。实际输入文件和原论文是唯一事实依据，不依据题面领域标签补造数据。

## 3. 输出契约

- 必须产出 `/app/output/result.json`，顶层至少包含：
  - `case_id`：字符串；
  - `status`：`ok | partial | insufficient_evidence | input_error` 之一，诚实标注；
  - `reproduction`：`scope`（选定的子场景）、`grade`（`reproducible | partially_reproducible | not_reproducible | not_assessed`）、`conclusion`、`seven_stage`（七环节各一个对象）；
  - `artifacts`：六类中间产物的组装（`plan`、`parameter_table`、`environment_snapshot`、`comparison_table`、`attribution`、`evidence_map`）；
  - case.json `output_contract` 的**全部字段**（原样键名，缺值给 `null`/`[]`，未知字段保留）；
  - `sources`（每条含 `locator` 与逐字 `quote`）、`uncertainty`（`not_reported` / `conflicts` / `low_confidence`）、`pending_human`、`limitations`、`errors`、`degradations`、`change_log`、`runtime`。
- 除 result.json 外，`finalize` 确定性生成 `report.md`、`comparison_table.csv`、`parameter_table.csv`；工作目录保留中间产物 `plan.json`、`evidence_map.json` 等。
- 关键结论、数值、超参、指标必须能回到材料中的逐字片段（locator + quote）；冲突信息两项都记录并标 `source_conflict`，不静默择一。

## 4. 中间表示与数据流（本版核心设计）

- 中间产物是**结构化 JSON**，构成一条可审计链：`plan.json`（计划与事前容差）→ `parameter_table.json`（参数复原）＋ `environment_snapshot.json`（环境快照）→ `comparison_table.json`（结果对比）→ `attribution.json`（差异归因）→ 复现结论；`evidence_map.json` 是贯穿全程的逐字证据仓库。
- `plan.json`：复现计划、最小复现路径、材料清单（每项含 `item/kind/source/version/status`，缺失项显式登记）、**事前声明的容差**（`declared_tolerance.abs/rel`）。
- `parameter_table.json`：每项含 `name/paper_value/code_default/chosen_value/basis/conflict`，`basis ∈ {paper_explicit, code_inferred, self_set, not_reported}`，论文与代码默认值冲突时记 `conflict.kind=paper_vs_code`。
- `comparison_table.json`：每项含 `metric/paper_value/reproduced_value/abs_tol/rel_tol/deviation_abs/deviation_rel/within_tolerance/comparison_basis/difference_kind`；`comparison_basis ∈ {same_data_same_eval, same_data_diff_eval, diff_data_same_eval, diff_data_diff_eval, unreported}`。
- `attribution.json`：每项含 `metric/deviation_abs/cause/reason/confidence`，`cause ∈ {environment, data, implementation, paper_insufficient, eval_script, numeric_fluctuation, unknown}`。
- `evidence_map.json`：每条证据含 `id/locator/quote/kind/used_by`，`used_by` 反指它支撑了哪些参数或指标，使每个数值都能回到原文。
- result.json 从这些中间产物组装，评分器可按 `evidence_map` 与 `sources` 逐条复核；六类产物的字段定义见 `references/artifact-schema.md`。

## 5. 执行流程与时间预算

总预算 900 秒、64 次模型请求。**前 3 分钟内必须先落盘 result.json 骨架**，此后只对同一文件增量修改，每次修改 append `change_log`。

Step 0（0–3 min，≤4 次请求）——建骨架：

```bash
python3 scripts/main.py bootstrap --input /input --output /app/output --work /app/work
```

输入 `/input` 全部文件，输出 `result.json` 骨架 + `/app/work/plan.json` + `/app/work/evidence_map.json` + `/app/work/state.json`。此步必须写盘成功；写盘失败也要退出码 0 并打印最小合法 JSON。

Step 1（3–7 min，≤20 次请求）——材料定位 + 环境配置：读论文与材料，核实论文身份（DOI/arXiv/标题/版本）、代码仓库（URL/commit/许可证）、数据（版本/访问要求）；填 `plan.json` 材料清单与最小复现路径，缺项显式写入 `missing`；记录 `environment_snapshot`（依赖版本、硬件、随机种子、与论文声明不一致处）；证据写入 `evidence_map`。

Step 2（7–11 min，≤22 次请求）——参数复原 + 代码运行：把正文/附录/代码默认值对齐成 `parameter_table`，标注取值依据与冲突；按论文复原环境与参数实际运行命令（不按仓库默认值），记录命令、commit、数据版本、种子、退出状态与日志摘要到 `seven_stage.code_run`。

Step 3（11–13.5 min，≤12 次请求）——结果比较 + 差异归因 + 结论：用 `python3 scripts/main.py util compare --paper … --reproduced … --rel-tol …` 确定性计算偏差；填 `comparison_table`（区分数值波动与方法性差异）、`attribution`（环境/数据/实现/描述不足/评价脚本五类）；给出 `grade` 与 `conclusion`。

Step 4（13.5–15 min，≤6 次请求）——定稿与自检：

```bash
python3 scripts/main.py finalize --output /app/output --work /app/work
python3 scripts/main.py verify --output /app/output
```

生成 `report.md`、`comparison_table.csv`、`parameter_table.csv` 并校验 result.json；`verify` 退出码非 0 时修复后重跑。预留最后 60 秒；时间不足时先保证 result.json 合法，再补 artifacts。

最小调用示例（示意输出，非正式案例结果）：

```text
bootstrap ok: case_id=case:… status=partial materials=3
finalize ok: hash=… grade=reproducible
verify ok: case_id=… status=ok hash=…
selftest: 8 passed, 0 failed
```

> 以上输出仅为接口示意，标明为示例，不冒充任何正式案例结果。

## 6. 核心方法约定

- **容差事前声明**：Step 0/1 就在 `plan.declared_tolerance` 写清 `abs`/`rel` 容差；比较时用同一容差，不事后改口径。`compare_metric` 同时给 abs 与 rel 时须同时满足。
- **参数取值依据**：论文明确给出 → `paper_explicit`；仅代码默认值 → `code_inferred`；复现者自行设定 → `self_set`（必须写理由）；两者皆无 → `not_reported`（不猜测补齐）。
- **差异归因**：先区分 `numeric_fluctuation`（随机种子/浮点，在容差内）与方法性差异（`environment/data/implementation/eval_script/paper_insufficient`）；无法归因就写 `unknown`，不强行下结论。
- **证据**：每个结论/数值/超参/指标给 `locator`（如 `materials/paper.pdf#p3.col2.b12`）+ 逐字 `quote`；冲突两者都记；缺失标 `not_reported`。
- **确定性**：JSON 键序固定、CSV 列序固定、无随机成分；`content_hash()` 只对排除 `runtime/change_log` 后的确定性子集取 SHA-256，保证同输入两次产物一致。
- 规则细节与容错边界见 `references/checklist.md`。

## 7. 自检清单

逐条勾选，对应评分维度：

- [ ] 实际效果：论文身份、代码仓库、数据、许可证、依赖均已定位到具体版本，缺失项显式写入 `missing`；
- [ ] 实际效果：关键超参与数据切分按论文复原，取值依据标注 `paper_explicit/code_inferred/self_set`，冲突已记录；
- [ ] 实际效果：复现指标与论文表格/曲线对齐，偏差落在事前声明的容差内，差异被正确归因；
- [ ] 实际效果：`grade` 与 `conclusion` 有依据，可复现路径（commit+环境+数据+命令）齐全；
- [ ] 使用增益：容差比较、参数分类、证据校验由脚本完成，减少人工核对条目数；
- [ ] 使用增益：同输入两次运行产物一致（`content_hash` 与 CSV/report 逐字节一致）；
- [ ] 创新增益：plan→参数表→对比表→归因→结论的中间产物链至少完整落地一次；
- [ ] 可靠体验：空输入/坏 JSON/坏编码不崩溃，退出码 0；
- [ ] 可靠体验：仓库不可访问、依赖冲突、算力不足、数据需申请、评价脚本缺失、结果对不上均已识别并处置；
- [ ] 生态贡献：文档齐备、中间产物 schema 与容差/归因分类规则可复用。

自检命令（不访问网络）：

```bash
python3 scripts/main.py selftest
```

## 8. 降级策略

- 缺数据/缺仓库/缺原始结果：状态降为 `insufficient_evidence` 或 `partial`，缺项写入 `pending_human` 与 `limitations`，不编造数值、日志或复现结论。
- 缺软件（依赖冲突、算力不足、OCR/渲染不可用）：标 `missing_software`，使用可用部分并诚实降级为 `partial`；不伪造运行记录。
- 坏 JSON/坏编码/文件超限：捕获后记入 `errors`/`degradations`，继续处理其余材料。
- 结果对不上：保留两份对比值并记 `source_conflict`，归因 `unknown` 若确实无法判定。
- 任何中途异常：保留已落盘的 partial result.json，记录 `errors`，进程不崩溃，不留空文件。

## 9. 边界

- 组织方合成试验不是原作者代码、物理实验或全量 PMLB 复现；缺失原始数据/仓库明确保留，不冒充正式复现结论。
- 一个 Skill 只解决“复现与验证”一类任务，不承载通用文献检索或泛化问答。
- 不虚构 DOI、commit、版本号、指标或分数；所有数值来自实际读取的材料或实际运行结果。
