# 交付前检查清单（阶段 2–3 逐条核验）

对照本题四个考察点「认得准、讲得清、推得顺、算得回」与评分维度逐条勾选。任何一条不满足，先在 result.json 里补证据或标注降级，再落盘。

## A. 认得准（结构还原）
- [ ] 每个公式的 LaTeX 与原文符号、上下标、括号层级、希腊字母、单位一一对应，不合并、不丢项。
- [ ] 分式分子/分母、上下标归属、根指数、矩阵行列由 `source_id` 可回溯。
- [ ] 对每个公式运行了括号/大括号配平检查（`formulas.brace_balance`），无 `brace_problems`。
- [ ] 公式编号与原文一致；截断或无法解析处已标 `extraction_failed`/`image_formula`/`scanned`。

## B. 讲得清（变量表）
- [ ] 每个符号有 `token`、`role`、`provenance`、`unit`、`value_range`、`definition_locator`。
- [ ] `provenance` 三态齐全：`defined_in_text` 有逐字 quote，`inferred_from_context` 有推断依据，`common_knowledge` 已与原文区分。
- [ ] 未定位的符号写 `unresolved` 并进 `uncertainty.not_reported`，不按常识补定义/单位。
- [ ] 变量表覆盖所声明公式的全部符号，而不只是首行公式。

## C. 推得顺（推导分步）
- [ ] 关键推导拆成可检查步骤，每步标明所用假设、近似、边界条件。
- [ ] 跨公式引用标出依赖 `source_id`（`dependencies[]`），读者能判断这一步为什么成立。
- [ ] 无原文支撑的推导不写为事实；C02 缺失分支标 `partial`/`insufficient_evidence`。

## D. 算得回（数值核验）
- [ ] 可计算公式代入复算，记录 `expr`/`variables`/`value`/`expected`/`status`。
- [ ] 中间值与成立范围可复跑；符号、单位、数量级错误标 `numeric_mismatch`。
- [ ] 无可复算数据写 `cannot_check`，不反推公式、不把未知填 0。

## E. 可核验性（证据溯源）
- [ ] 每条结论都有 `locator` + 逐字 `quote`（`sources` 数组）。
- [ ] 冲突信息两项都记录并标 `source_conflict`，不静默择一。
- [ ] `uncertainty` 的 `not_reported`/`conflicts`/`low_confidence` 非空时与正文一致。

## F. 完整性与诚实性
- [ ] `output_contract` 全部字段在顶层原样回填，未知键保留。
- [ ] `status` 四态如实：`ok`/`partial`/`insufficient_evidence`/`input_error`。
- [ ] `change_log` 记录每次落盘；无编造运行记录、无伪造评测分数。

## G. 运行稳定性
- [ ] `python3 -B scripts/main.py --help`、`scripts/formulas.py --help`、`scripts/selftest.py` 均退出码 0。
- [ ] `python3 -B scripts/main.py --verify --output /app/output` 退出码 0。
- [ ] 同一输入重复运行结果一致（确定性）。

全部通过后再提交；未通过项在 `limitations`/`pending_human` 中如实说明，而不是删除检查项。
