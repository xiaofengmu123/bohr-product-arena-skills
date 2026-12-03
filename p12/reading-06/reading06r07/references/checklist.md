# 复现工作流规则与检查清单（供 Agent 逐步勾选）

本文件是 SKILL.md 的可执行细则，回答“找得齐 / 跑得对 / 对得上 / 讲得清”四个问题。
所有关键结论必须回到材料逐字片段（locator + quote），缺值写 `not_reported`，
冲突双记录并标 `source_conflict`，读不出写 `extraction_failed`，绝不编造。

## 1. 容差必须先于运行声明

- 比较口径：明确是相对误差还是绝对误差、统计对象（均值/中位数/末轮/最佳）、
  数据切分（train/val/test）与随机种子。
- 容差优先级：① 论文/附录/case.json 显式给出 → ② 从代码测试脚本推断 →
  ③ 缺省 `tol_rel=1e-3, tol_abs=0`（**须在 uncertainty.low_confidence 标注为
  自行设定**，不得冒充论文值）。
- 判定统一用 `python3 -B scripts/main.py compare ...`，返回
  `within_tolerance` / `outside_tolerance`，避免心算误差。

## 2. 参数复原三分类（必须逐项标注依据）

| 类别 | 含义 | 登记方式 |
|---|---|---|
| paper-declared | 论文正文/附录明确给出 | sources 给 locator+quote |
| code-inferred | 从仓库/脚本默认值或常量推断 | 标注推断位置与不确定性 |
| self-set | 论文与代码都未给出，Agent 自行设定 | 写入 low_confidence 与 pending_human |

同一参数在正文、附录、代码默认值间冲突时，三者都记录并标 `source_conflict`，
在归因表中说明最终取值依据，不静默择一。

## 3. 差异归因分类（每项只能落到一个主因，可附次要因）

- `environment`：依赖版本、硬件/驱动、随机数实现、精度（fp32/fp64）差异。
- `data`：数据版本、切分、预处理、采样顺序差异。
- `implementation`：算法实现、初始化、早停、评估脚本差异。
- `insufficient_description`：论文未给出可复现所需信息，无法判定。
- `none`：在容差内一致，无需归因。
- `not_run`：方法缺失/超时/崩溃，未产生可比较结果，不得伪造指标。

## 4. 复现结论分级

- `reproducible`：关键指标在容差内，环境与参数可复原，他人可重跑。
- `partially_reproducible`：部分指标在容差内，其余差异已归因或已登记缺口。
- `not_reproducible`：关键指标在容差外且归因明确（实现/数据/描述不足）。
- `undetermined`：材料不足或方法未跑通，写 `not_reported`/`pending_human`。

## 5. 逐条检查清单（对照评分维度）

- [ ] 材料定位：论文/代码/数据/依赖/许可证是否定位到具体版本，缺失项显式登记。
- [ ] 环境配置：依赖版本、硬件、随机种子、精度是否记录，并与论文声明核对。
- [ ] 参数复原：每个关键参数标注 paper-declared / code-inferred / self-set 三类。
- [ ] 代码运行：两份候选方法是否真实运行，命令、退出码、stdout/stderr、耗时已记录。
- [ ] 结果比较：口径、容差、统计方式已声明，偏差用 compare 子命令判定。
- [ ] 差异归因：每条偏差落到 environment/data/implementation/insufficient_description。
- [ ] 复现结论：给出 reproducible / partially / not / undetermined 分级及依据。
- [ ] 证据溯源：每个数值与结论都有 locator + quote，冲突双记录。
- [ ] 诚实性：未报告不编造，缺软件/缺数据写 limitations，不伪造运行记录。
- [ ] 结果契约：result.json 含 case_id、status、全部 output_contract 字段、
      sources、uncertainty、pending_human、change_log，verify.py 退出码 0。

## 6. 鲁棒性底线（本版强化方向）

- 空输入、坏 JSON、缺参数、超大文件（>2MB）、方法崩溃都必须优雅降级，
  退出码 0 且 result.json 合法；错误写入 errors/degradations，不覆盖真实状态。
- 方法运行前先验证：文件存在、可读、大小上限、扩展名、超时（默认单方法 ≤120s），
  任一失败标 `not_run` 并给出可人工接管位置。
