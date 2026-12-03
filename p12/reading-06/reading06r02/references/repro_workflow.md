# 复现工作流：七步闭环与证据规范

本文是 SKILL.md 第 4 节执行流程的方法细节，供 Agent 在阶段 1–2 逐环节落实。核心要求：每一步的结论都能回到原文/仓库/日志的逐字片段（locator + quote），未报告与冲突显式登记，不静默择一、不编造。

## 1. 材料定位（找得齐）

- 对论文声明的**代码、数据、参数、依赖、许可证、随机种子、评价脚本**逐项建立登记行：`来源`（正文/附录/仓库/日志）、`版本或 commit`、`定位`（页码/路径/行号）、`状态`（found / missing / version_unpinned / needs_application）。
- 缺失或版本未钉死的项写 `missing`/`version_unpinned`，进入 `uncertainty.not_reported`，**不允许跳过**。
- 定位符建议：PDF 用 `paper.pdf#p5.sec3.para2` 或 `#p5.tab2.row3`；仓库用 `repo/experiments/main.py:42`；日志用 `logs/train.log:L128`。

## 2. 环境配置（跑得对的前提）

- 记录依赖与版本（requirements/environment/lockfile）、硬件与驱动、随机种子、关键系统设置，产出 `environment.json` 快照，注明哪些项来自论文声明、哪些来自本机重建。
- 论文声明值与本机重建值不一致时，两项都记录并标 `source_conflict`，再说明采用值与理由。

## 3. 参数复原（三类依据）

每个关键参数必须标 `basis`，只能取三类：

| basis | 含义 | 示例定位 |
|---|---|---|
| `paper_stated` | 论文正文/附录明确给出 | 正文超参表、附录算法 |
| `code_inferred` | 从仓库代码默认值/日志推断 | `config.py` 默认值、`train.log` 命令行 |
| `self_set` | 论文与代码均未给出，复现者自行设定 | 必须写明取值理由 |

正文、附录、代码默认值三者冲突时，三处都登记并标 `source_conflict`，最终采用值单独说明依据。`self_set` 参数不得伪装成论文给出。

## 4. 代码运行（跑得对）

- 记录命令、环境、退出码、耗时与关键输出行；失败时保留完整报错与失败点，标 `not_reproduced`/`environment_blocked`。
- 不伪造运行日志、不把“预期输出”写成“实际输出”。无法运行必须进 `pending_human` 或 `limitations`。

## 5. 结果比较（对得上）

- 用 `scripts/compare.py` 逐指标对齐：`paper_value`（论文表格/曲线/文字）、`repro_value`（复现输出）、`tolerance_abs`/`tolerance_rel`（**事前**声明，事后补设容差不算）。
- 写明比较口径（同数据集切分？同 epoch？同统计方式？）。口径不可比则标 `incomparable`，不硬凑。
- 判定：`within_tolerance` / `outside_tolerance` / `tolerance_unspecified` / `paper_unreported` / `not_reproduced`。

## 6. 差异归因（讲得清）

偏差超出容差时，归因到具体且可核验的原因之一，并给出证据：

| 归因 | 含义 | 需要证据 |
|---|---|---|
| 环境差异 | 依赖/硬件/驱动不同 | 环境快照对照 |
| 数据差异 | 数据版本/切分/预处理不同 | 数据版本与切分脚本 |
| 实现差异 | 代码与论文算法不一致 | 代码行与论文段落对照 |
| 描述不足 | 论文关键细节缺失导致无法复原 | 缺口清单 |
| 数值波动 | 随机性/浮点引起的可容忍波动 | 多次运行方差 |

## 7. 复现结论（分级）

结论必须分级并给依据：`reproduced`（关键指标在容差内）、`partially_reproduced`（部分指标在容差内）、`not_reproduced`（关键指标不在容差内或无法运行）、`inconclusive`（材料不足无法判定）。分级写入 `report.md` 与 result.json 对应字段，附证据链接。
