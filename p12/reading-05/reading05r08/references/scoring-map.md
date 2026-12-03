# 评分维度 → 流程 → 自检项 映射表

本文件把平台 5 个评分维度、每个评分点逐条映射到本 Skill 的执行阶段、脚本动作与可勾选自检项。执行时按本表核对，不满足即回改，不写无依据的自述。

## 1. 实际效果（40 分）

| 评分点 | 分值 | 必须交付的产物 | 对应流程 | 对应自检项 |
|---|---|---|---|---|
| 任务完成度 | 15 | LaTeX + 变量表 + 推导说明（不只贴一段 LaTeX） | 阶段 1 解析 MathML/PDF；阶段 2 逐字段回填 | 自检 2、3、5 |
| 结果正确性 | 15 | 上下标、括号层级、希腊字母、单位与原文一一对应；变量解释符合原文定义；数值代入算对 | 阶段 1 `formulas.py parse-xml`；阶段 2 三分类变量表 + `check` 核验 | 自检 3、4、7 |
| 结果完整性 | 5 | 覆盖变量表、推导步骤、边界条件与核验结论，不只给首行公式 | 阶段 2 填全 output_contract 全部字段 | 自检 5、6 |
| 结果可核验性 | 5 | 每个符号定义指回原文位置；每步推导与数值代入可复跑 | 阶段 2 回填 locator+quote；阶段 3 selftest | 自检 6、8 |

落地动作：

- 每个公式必须产出三件套：`latex`（结构保真）、`symbols`（变量表）、`locator`（来源定位）。
- 变量表每条记录必须带 `source` 字段，取值只能是 `原文定义 / 上下文推断 / 常识补充` 之一；缺来源一律 `not_reported`。
- 数值核验用 `python3 -B scripts/formulas.py check --expr ... --values ... --expected ...`，记录 computed/absolute_error/sign_mismatch/order_of_magnitude_error。

## 2. 使用增益（25 分）

| 评分点 | 分值 | 本 Skill 的增益来源 | 对应自检项 |
|---|---|---|---|
| 质量增益 | 15 | MathML 结构保真转 LaTeX，减少符号错位/漏项；三分类变量表避免常识混入原文 | 自检 3、4 |
| 效率增益 | 5 | 一次 `parse-xml` 同时产出 structure.json + symbols.json，减少回原文找定义、手工比对 | 自检 11 |
| 增益可验证性 | 5 | 同一输入两次运行结果一致（确定性）；`--self-test` 可复跑降级路径 | 自检 10、12 |

落地动作：

- 中间产物（structure.json、symbols.json、verification.json）保留在 `/app/output/`，供他人复跑。
- 不在 result.json 中写“提升了多少”的自述；用可复现的中间产物与确定性别名证明增益。

## 3. 创新增益（15 分）

| 评分点 | 分值 | 本 Skill 的新增能力 | 对应自检项 |
|---|---|---|---|
| 新增能力 | 5 | MathML 节点级还原（mfrac/msub/msup/msubsup/msqrt/mroot/mtable/mfenced/munder/mover）成可校验 LaTeX | 自检 2、3 |
| 方法改进 | 5 | 符号三分类溯源 + 同字形多字体歧义检测 + 括号平衡检测 + ast 安全数值核验 | 自检 4、7、9 |
| 创新证据 | 5 | `consistency` 子命令输出的歧义/不平衡/依赖清单，可回原文复核 | 自检 8、9 |

落地动作：

- 一致性检查结果（variant_ambiguity / unbalanced_brace 等）必须写回 result.json 的 `uncertainty.conflicts` 或 `low_confidence`，并给出原文 locator。

## 4. 可靠体验（10 分）

| 评分点 | 分值 | 要求 | 对应自检项 |
|---|---|---|---|
| 调用与易用性 | 3 | 三个脚本 `--help` 退出 0；调用路径写相对路径 | 自检 1、12 |
| 运行稳定性 | 4 | 不同版式/公式类型/重复运行持续产出可用结果；确定性 | 自检 10、11 |
| 异常处理 | 3 | 图像模糊、公式截断、符号歧义、单位缺失、代入无解、权限不足逐一处置 | 自检 11、13 |

落地动作：

- 公式截断/无文字层/图片型公式 → `limitations` 标 `truncated` / `scanned` / `image_formula`，进 `pending_human`。
- 代入无解（除零/未知符号）→ `check` 返回 `evaluate_failed`，不伪造中间值。
- 权限不足/写盘失败 → bootstrap 降级为最小合法产物，进程退出 0。

## 5. 生态贡献（10 分）

| 评分点 | 分值 | 本 Skill 提供的可复用资源 | 对应自检项 |
|---|---|---|---|
| 文档完整性 | 3 | SKILL.md + 本表 + formula-conventions.md；写清用途、契约、限制、失败处理 | 自检 14 |
| 资源可复用性 | 4 | formulas.py（含符号映射表、MathML 元素覆盖清单）、selftest.py、变量表/核验模板 | 自检 14 |
| 分享推广价值 | 3 | 符号约定与三分类规范可直接迁移到其他论文公式任务 | 自检 14 |

## 执行顺序

1. 阶段 0：`bootstrap.py` 落盘骨架（前 3 分钟）。
2. 阶段 1：`formulas.py parse-xml` 产出结构；无 XML 走 PDF 文本 + 公式行定位。
3. 阶段 2：按本表逐评分点回填 result.json 字段与证据。
4. 阶段 3：`selftest.py` 逐条勾选；未过则修复重跑，不提交未通过产物。
