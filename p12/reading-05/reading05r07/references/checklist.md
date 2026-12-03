# 自检与评分维度对照清单

提交前逐条勾选；每项对应一个评分要点。带「可自动」的项由 `scripts/verify.py --selftest` 覆盖。

## A. 调用与易用（可靠体验 3 分）

- [ ] SKILL.md 有 name / description / version frontmatter，说明用途、适用条件与不适用场景。
- [ ] 输入/输出契约、脚本调用路径（`scripts/*.py` 相对路径）、依赖写清楚。
- [ ] 变量定义与数值代入的 JSON 格式在 references 中有示例，他人可按说明独立使用。

## B. 运行稳定性（可靠体验 4 分）

- [ ] `scripts/bootstrap.py --help`、`scripts/formulas.py --help`、`scripts/verify.py --help` 退出码 0（可自动）。
- [ ] `scripts/verify.py --selftest` 全绿：空输入/坏 JSON/缺参数/超大文件/有效 MathML/契约校验（可自动）。
- [ ] 重复运行同一输入结果一致（布局确定性，时间戳仅用于 change_log）。

## C. 异常处理（可靠体验 3 分 + 鲁棒性重点）

- [ ] 空输入目录 → `status=insufficient_evidence`，不抛异常，仍有合法 result.json（可自动）。
- [ ] 坏 JSON / 坏编码 → `status=input_error` 或 partial，记入 errors，继续处理其余材料（可自动）。
- [ ] 缺 `--input/--output/--work` → 使用 `/input /app/output /app/work` 缺省（可自动）。
- [ ] 单文件 >2MB → 跳过并记入 degradations，不崩溃（可自动）。
- [ ] 无 MathML 表示（如 C02）→ `parsed.representation=absent`，涉及推导/复算标 partial/insufficient_evidence，不反推、不填 0。

## D. 任务完成度与正确性（实际效果 30 分）

- [ ] 公式结构被完整还原为 LaTeX：分式、上下标、括号层级、希腊字母、矩阵/分段函数不错位、不丢项。
- [ ] 每个公式有 `id`、`source`、`locator`、`latex`，可回到原文定位。
- [ ] 变量表覆盖公式中出现的符号，且三级 provenance 标注正确。
- [ ] 推导步骤写明假设、近似、边界条件与跨公式依赖。
- [ ] 可计算公式代入数值复算，记录中间值与成立范围。

## E. 完整性（实际效果 5 分）

- [ ] 所声明公式的变量表、推导步骤、边界条件、核验结论都覆盖，不只给首行公式。
- [ ] output_contract 全部字段回填（缺值 null/[]），未知字段保留、不改名。

## F. 可核验性（实际效果 5 分 + 增益可验证性 5 分）

- [ ] 每个符号定义、每步推导、每次数值代入都有 locator + 逐字 quote。
- [ ] 冲突来源都记录并标 `source_conflict`，不静默择一。
- [ ] `sources` 每项含 locator + quote；`uncertainty` 含三个数组。

## G. 诚实性

- [ ] 未报告内容不编造；缺软件/缺数据写入 limitations，不伪造运行记录。
- [ ] `assumed` 常识补充与 `explicit` 原文定义严格区分，不把常识当原文。
- [ ] 不编造评测分数、白板结果或预写答案。

## H. 交付前总检查

- [ ] `result.json` 存在、合法 JSON、含 case_id/status/全部契约字段/sources/uncertainty/pending_human/change_log。
- [ ] 除 result.json 外，`full_formulas.md` 等可编辑产物已生成。
- [ ] `scripts/verify.py` 对最终 result.json 退出码 0。
