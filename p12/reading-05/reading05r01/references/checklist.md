# 自检清单：评分维度对照

交付前逐条勾选。每条对应原题评分维度的可核验点，勾选时以**实际运行产物**为准，不以文字自述代替。

## A. 实际效果（40 分）

- [ ] 任务完成度（15）：公式不是只贴一段 LaTeX，而是结构化表达 + 变量表 + 推导说明 + 核验结论。检查 `result.json` 契约字段是否填了 `formulas`/`variables`/`derivations`/`verifications` 四类内容，而非单一字符串。
- [ ] 结果正确性（15）：逐条比对 LaTeX 与原文 MathML——上下标（`msup`/`msub`/`msubsup`）、分式（`mfrac`）、根式（`msqrt`/`mroot`）、括号层级（`mfenced`/`mrow`）、希腊字母、单位是否一一对应。可用 `scripts/selftest.py` 的 latex 用例 + 手工抽查首条公式。
- [ ] 结果完整性（5）：声明的公式是否覆盖变量表、推导步骤、边界条件与核验结论，而不是只给首行公式。检查 `evidence_map` 四层是否齐全。
- [ ] 结果可核验性（5）：每个符号定义能否指回原文位置，每步推导与数值代入能否按记录复跑。检查每个结论是否都有 `locator + quote`，`verifications` 是否有 `computed/expected/abs_error`。

## B. 使用增益（25 分）

- [ ] 质量增益（15）：相比不加载 Skill 的基础 Agent，是否稳定产出结构保真 LaTeX + 逐字溯源。验证方式：同一案例跑两次，比对公式 LaTeX 是否一致、是否保留分式上下标。
- [ ] 效率增益（5）：是否减少回原文找定义、手工比对符号、重复代入。检查 `variables.md` 是否已给出定义定位，避免反复查找。
- [ ] 增益可验证性（5）：是否保留可复跑的中间产物（`formulas.md`/`variables.md`/`bindings.json`）。确认 `--patch`/`--verify` 输入可重建同一 result.json。

## C. 创新增益（15 分）

- [ ] 新增能力（5）：MathML→LaTeX 结构还原 + 变量溯源 + 安全数值核验是否为基础 Agent 难以稳定实现的能力。
- [ ] 方法改进（5）：证据三态（original_definition/context_inference/not_found）+ 细粒度 evidence_map 是否带来实质改进。
- [ ] 创新证据（5）：`scripts/selftest.py` 是否能用合成 fixture 独立证明转换与核验正确性（`python3 -B scripts/selftest.py` 退出码 0）。

## D. 可靠体验（10 分）

- [ ] 调用与易用（3）：`python3 -B scripts/main.py --help` 退出码 0，参数 `--input/--output/--work` 缺省正确。
- [ ] 运行稳定性（4）：重复运行结果一致（`selftest.py` 的 determinism 用例通过）；不同公式类型（分式/上下标/根式/矩阵/希腊字母）不崩溃。
- [ ] 异常处理（3）：图像模糊、公式截断、符号歧义、单位缺失、代入无解、权限不足分别有对应处置（`limitations`/`low_confidence`/`not_reported`/`evaluation_failed`）。

## E. 生态贡献（10 分）

- [ ] 文档完整性（3）：SKILL.md 写清用途、适用条件、调用方式、输入输出、异常处理、限制。
- [ ] 资源可复用性（4）：Skill 本体、脚本、MathML 转换规则、变量表模板、核验脚本能否被他人复用。
- [ ] 分享推广价值（3）：是否沉淀可分享的公式解析方法与案例模板（`references/mathml-conventions.md`）。

## 降级场景逐项验证

| 场景 | 期望结果 |
|---|---|
| 空输入目录 | 退出码 0，`status=insufficient_evidence` |
| 坏 JSON | `status=input_error`，仍写合法 result.json |
| 缺公式表示（C02） | `status=insufficient_evidence` + limitations，不反推不填 0 |
| 单文件 >8MB | 跳过并记 `degradations` |
| 写盘失败 | 最小合法产物（case_id+status+limitations） |
| 重复运行 | 布局与字段值一致（change_log/runtime 时间戳除外） |
