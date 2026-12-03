# 逐条自检清单

交付前按顺序逐条勾选；任一条不满足都应回到对应阶段修复，而不是跳过。

## A. 调用与易用（评分维度：可靠体验）
- [ ] SKILL.md 有合法 frontmatter（name / description / version）。
- [ ] 脚本用相对路径 `scripts/xxx.py` 调用，`python3 -B scripts/xxx.py --help` 退出码 0。
- [ ] 输入/输出/工作目录的缺省值与运行时契约一致（/input、/app/output、/app/work）。

## B. 输出契约完整（评分维度：实际效果·完整性）
- [ ] result.json 存在、合法 JSON、可重新 `json.load`。
- [ ] case_id 非空；status ∈ {ok, partial, insufficient_evidence, input_error}。
- [ ] output_contract 的全部键都在顶层、键名原样、无漏键、无改名。
- [ ] sources / uncertainty / pending_human / change_log 四元字段齐备且形状正确。
- [ ] 每个 null 契约字段都已列入 `uncertainty.not_reported` 或 `degradations`。
- [ ] `python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json` 退出码 0。

## C. 认得准（公式结构还原）
- [ ] 分式、上下标、括号层级、希腊字母、单位不错位、不合并、不丢项。
- [ ] 有公式编号时保留编号，并与 source locator 对应。
- [ ] 还原的 LaTeX 通过 `formula.py lint`（括号/环境平衡），有条件时经 latex-compiler 编译通过。

## D. 讲得清（变量表）
- [ ] 每个符号有定义、取值范围、单位（缺的写 not_reported，不用常识冒充原文）。
- [ ] 每符号标注来源类别：原文定义 / 上下文推断 / 常识补充。

## E. 推得顺（推导说明）
- [ ] 关键推导拆成可检查步骤；每步标假设、近似、边界条件。
- [ ] 跨公式引用（用了哪个公式编号）明确写出。

## F. 算得回（数值核验）
- [ ] 可计算结论有代入数值、中间值与成立范围。
- [ ] 对符号/单位/数量级错误给出检查结论；无原始数据时不反推、不填 0。

## G. 可核验性（评分维度：实际效果·可核验性）
- [ ] 每个数值、定义、步骤、代入都能指回 locator + 逐字 quote。
- [ ] 冲突来源两项都记录并标 source_conflict，不静默择一。

## H. 诚实与异常（评分维度：可靠体验·异常处理）
- [ ] 空输入、坏 JSON、缺输入各降级为合法 result.json，`selftest.py` 退出码 0。
- [ ] 缺数据/缺软件如实写入 limitations（encrypted / scanned / image_formula / garbled_font / missing_software），不编造运行记录。
- [ ] 无公式表示分支（无 MathML、无可复算原始数据）对推导/复算标 partial/insufficient_evidence，不反推、不把未知量填 0。

## I. 文档与复用（评分维度：生态贡献）
- [ ] references/contract.md 与 references/checklist.md 与提交版本一致。
- [ ] 说明完整调用步骤、适用范围、限制与失败处理，他人可独立复现。
- [ ] 不提交预制正式答案；示意输出标注为示例。
