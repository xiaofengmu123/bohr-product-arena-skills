# 复现工作流规则与检查清单

## 1. 七环节闭环（评分主线）

每份 result.json 的 `reproduction.seven_stage` 覆盖七环节，逐环节勾选：

- [ ] **material_location（材料定位）**：论文身份（DOI/arXiv/标题/版本）、代码仓库（URL/commit/许可证）、数据（版本/访问要求）、依赖与评价脚本均已定位到具体版本；缺失项显式登记到 `plan.missing`。
- [ ] **environment（环境配置）**：OS/Python/硬件/驱动/依赖版本/随机种子/系统设置已记录；与论文声明不一致处写入 `environment_snapshot.inconsistencies`。
- [ ] **parameters（参数复原）**：正文、附录与代码默认值对齐成可执行参数表；每项标注取值依据，冲突保留两份原值。
- [ ] **code_run（代码运行）**：命令、commit、数据版本、种子、退出状态、日志摘要可复核；环境与参数按论文复原，不按仓库默认值随手设。
- [ ] **comparison（结果比较）**：复现输出与论文表图/曲线/指标对齐，口径、容差、统计方式明确，区分数值波动与方法性差异。
- [ ] **attribution（差异归因）**：每个偏差落到 environment/data/implementation/paper_insufficient/eval_script/numeric_fluctuation/unknown 之一，附证据。
- [ ] **conclusion（复现结论）**：给出 reproducible/partially_reproducible/not_reproducible/not_assessed 分级及依据，可复现路径（commit+环境+数据+命令）齐全。

## 2. 四问对照

- **找得齐**：声明材料是否定位到版本？缺失项是否显式登记而非跳过？许可证是否注明？
- **跑得对**：环境与关键参数是否按论文复原？是否区分论文给出/代码推断/自行设定？
- **对得上**：指标口径是否可比？偏差是否在**事前声明**的容差内？
- **讲得清**：差异是否归因到具体原因？他人能否按记录独立复核？

## 3. 容差设定规则

- 容差在 Step 0/1 写入 `plan.declared_tolerance.abs/rel`，比较阶段不得事后改口径。
- `abs`（绝对容差）与 `rel`（相对容差）同时给出时须同时满足；相对偏差以论文值为基准、对 0 取 epsilon。
- 无论文声明的容差时，按学科惯例设定并在 `note` 写清来源；不虚构“恰好通过”的容差。
- 偏差计算用 `python3 scripts/main.py util compare` 确定性完成，避免手算。

## 4. 参数取值依据

| basis | 含义 | 要求 |
|---|---|---|
| `paper_explicit` | 论文正文/附录明确给出 | 附 locator+quote |
| `code_inferred` | 仅代码/仓库默认值 | 标注推断依据 |
| `self_set` | 复现者自行设定 | `note` 写明理由 |
| `not_reported` | 论文与代码均无 | 不猜测补齐 |

冲突时 `conflict.kind=paper_vs_code`，两份原值都保留，绝不静默择一。

## 5. 差异归因分类

| cause | 触发示例 |
|---|---|
| `environment` | 依赖版本、硬件/驱动、随机种子与论文不一致 |
| `data` | 数据版本、切分、预处理不同 |
| `implementation` | 代码与论文描述不一致、仓库默认值 |
| `paper_insufficient` | 论文未给出足以复现的细节 |
| `eval_script` | 评价脚本/指标口径不同 |
| `numeric_fluctuation` | 随机性/浮点在容差内波动 |
| `unknown` | 无法判定，降 confidence |

方法性差异优先于数值波动解释；`numeric_fluctuation` 仅在偏差落在容差内时使用。

## 6. 状态与诚实性

- `status`：全部闭环且可复核 → `ok`；部分完成 → `partial`；材料不足 → `insufficient_evidence`；输入不可解析 → `input_error`。
- 未报告内容写 `uncertainty.not_reported`，不编造；冲突写 `uncertainty.conflicts` 并标 `source_conflict`。
- 缺软件/缺数据写 `limitations` 与 `pending_human`，不伪造运行记录；组织方合成试验不是原作者代码或全量复现，如实说明。
