# 交付自检与降级决策清单

对照评分维度逐条勾选；脚本 `scripts/verify.py` 校验结果的结构合法性，本清单校验方法与诚实性。

## A. 结构校验（verify.py 自动查）

- [ ] `/app/output/result.json` 存在且为合法 JSON
- [ ] `case_id` 为非空字符串
- [ ] `status` ∈ `{ok, partial, insufficient_evidence, input_error}`
- [ ] output_contract 全部字段存在（未填为 null，不删未知键）
- [ ] `sources` 为数组，每项含 `locator` 与 `quote`
- [ ] `uncertainty` 含 `not_reported`/`conflicts`/`low_confidence` 三数组
- [ ] `pending_human`、`change_log` 为数组
- [ ] 非 ok 状态已填写 `limitations`

## B. 早落盘校验（时间预算）

- [ ] 前 3 分钟已运行 bootstrap.py，result.json 骨架落盘
- [ ] `change_log` 首条为 `bootstrap_skeleton` 且带时间戳
- [ ] 之后每次落盘均追加 change_log，无空产物
- [ ] 重复运行结果一致（确定性，无随机成分）

## C. 完整性校验（找得齐/跑得对/对得上/讲得清）

- [ ] 代码、数据、参数、依赖、许可证逐项定位到版本，缺失项登记 not_reported
- [ ] 参数逐项标 `paper_stated`/`code_inferred`/`self_set`，冲突标 `source_conflict`
- [ ] 复现指标与论文值可比，容差为**事前**声明，判定写入 compare 结果
- [ ] 差异归因到环境/数据/实现/描述不足/数值波动，结论分级且可复核

## D. 诚实性校验

- [ ] 未报告数值不编造，缺软件/缺数据写入 limitations
- [ ] 不伪造运行日志、不伪造评分/评测结果
- [ ] 冲突信息两项都记录，不静默择一
- [ ] 字段状态四态齐全：reported / not_reported / source_conflict / extraction_failed

## 降级决策表

| 场景 | status | 关键动作 |
|---|---|---|
| case.json 缺失/坏 JSON/超限 | `input_error` | errors 记录，仍写合法骨架 |
| 输入目录为空 | `insufficient_evidence` | not_reported 列缺口 |
| 材料不足/无法判定 | `insufficient_evidence` | 不编造，列缺口 |
| 部分环节完成 | `partial` | limitations 列缺口，pending_human 列接管点 |
| 全部环节完成且可复核 | `ok` | 证据齐全 |
| 加密 PDF/扫描件/图片表格/乱码 | 保留 status，标 limitations | `encrypted`/`scanned`/`image_table`/`garbled_font` |
| 缺软件（OCR/运行环境） | `partial` | `missing_software`/`environment_unavailable` |
| 代码运行失败 | `partial` 或 `not_reproduced` | 记录命令+报错+失败点 |

## result.json 保留键（bootstrap.py 保证存在）

`case_id`、`status`、`sources`、`uncertainty`、`pending_human`、`change_log`、`errors`、`degradations`、`limitations`、`runtime`。output_contract 字段与上述键冲突时，保留键优先覆盖并记入 `degradations`。
