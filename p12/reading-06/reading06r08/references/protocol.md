# 复现协议细节：容差、归因分类与证据格式

本文件是 SKILL.md 第 5 节七环节闭环的执行细则，供 Agent 在阶段 1–4 逐条参照，避免把「结果对不上」笼统归为失败。

## 1. 容差判定

比较前必须先声明容差来源（论文明示 / 复现方案预设），不得事后放宽。用 `scripts/verify.py compare` 判定：

- `--mode abs`：`|got - ref| <= tol`，用于绝对误差指标；
- `--mode rel`：`|got - ref| / |ref| <= tol`（tol 为小数），用于相对误差指标；
- `--mode pct`：`|got - ref| / |ref| * 100 <= tol`（tol 为百分数）；
- 缺论文报告值：verdict=`insufficient_ref`，写入 `uncertainty.not_reported`。

判定的两种结果：
- `match`：差异在事前容差内，记为**数值波动**（numeric_noise），不算失败；
- `mismatch`：差异超容差，进入归因，不得只写「对不上」。

## 2. 差异归因分类

每项 mismatch 必须落到以下一类，并附 locator+quote 证据：

| 代码 | 含义 | 典型证据 |
|---|---|---|
| `env_diff` | 环境差异 | 依赖版本、硬件、驱动、随机种子与论文/原实现不一致 |
| `data_diff` | 数据差异 | 数据切分、预处理、缺失样本、版本不一致 |
| `impl_diff` | 实现差异 | 代码与论文公式/算法不一致、默认值覆盖了论文参数 |
| `paper_underreported` | 论文描述不足 | 论文未给出关键超参/口径/统计方式，无法唯一复原 |
| `numeric_noise` | 数值波动 | 在容差内，来自随机性/精度 |
| `unexplained` | 无法归因 | 证据不足以定位，写入 pending_human |

归因条目最小结构：`{metric, ref, got, tol, mode, verdict, cause, evidence[], note}`。

## 3. 参数复原三类依据

- `paper_stated`：论文正文/附录明确给出；
- `code_inferred`：从仓库代码默认值或配置推断；
- `agent_set`：论文与代码均未给出、由复现者按惯例设定。

正文、附录与代码默认值冲突时三者并列，标 `source_conflict`，取值依据以论文正文为最高优先级，但代码实际值必须如实记录。

## 4. 证据溯源格式

- locator 规范：`p<页>.<col|sec>.<block>` 或 `p<页>.t<表号>` / `p<页>.f<图号>`，PDF 逐页提取时用真实页码；OCR 结果加 `source=ocr`。
- quote 必须是逐字原文（可截断为含关键数值/结论的最小片段），不得改写、翻译或补全。
- 冲突信息：同一指标两个来源不一致时，两条都进 `sources`，并分别在 `uncertainty.conflicts` 里登记，不静默择一。

## 5. 运行与自检落盘顺序

1. `bootstrap.py` 落骨架（阶段 0）。
2. 每完成一环节：更新 result.json 对应字段、写对应可编辑产物（full_text/params/comparison/attribution/report），追加 change_log。
3. 定稿前 `verify.py validate`；发现非零退出按打印的问题清单修复后重跑。
4. 最终 `status` 只能由证据决定：契约字段全部有据→`ok`；部分有据→`partial`；材料不足→`insufficient_evidence`；输入坏→`input_error`。
