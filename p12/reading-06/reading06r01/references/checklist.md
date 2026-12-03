# 复现闭环清单与降级规则

本清单把"找得齐、跑得对、对得上、讲得清"落地为可勾选动作，供 Agent 在阶段 1–3 逐项执行；交付前逐条自查。

## 1. 七步闭环（实际效果 40 分）

- [ ] 材料定位：定位论文声明的代码、数据、参数、依赖、许可证到具体版本；缺失项显式登记，不默默跳过。
- [ ] 环境配置：记录依赖版本、硬件/驱动、随机种子、关键系统设置；识别与论文声明不一致处，输出可重建的环境快照。
- [ ] 参数复原：区分 `paper_declared`/`code_inferred`/`self_set`/`not_reported` 四类，冲突双记录。
- [ ] 代码运行：实际运行包内两份候选数值方法，记录命令、日志、退出码；失败不伪造成功记录。
- [ ] 结果比较：与论文表格/曲线/指标对齐，写明口径、容差、统计方式；区分数值波动与方法性差异。
- [ ] 差异归因：每条差异归到 environment/data/implementation/paper_underdescribed 之一，附证据。
- [ ] 复现结论：给出可复现/部分复现/不可复现分级结论及依据，附 commit、环境快照、数据版本、命令可重跑。

## 2. 证据溯源（可核验性 5 分 + 完整性 5 分）

- [ ] 每个关键结论、数值、图元都有 `locator` + 逐字 `quote`。
- [ ] `evidence_map` 每条含 8 个必需字段；`reported`/`source_conflict` 的 locator 与 quote 非空。
- [ ] 冲突信息两项都记录并标 `source_conflict`，不静默择一。
- [ ] 每个 `output_contract` 字段落入四态之一；无覆盖的字段被 `verify.py` 报出并修复。
- [ ] 未报告内容不编造；缺失数据/仓库显式保留为 `not_reported`/`pending_human`。

## 3. 降级规则（异常处理 3 分）

| 场景 | 处置 |
|---|---|
| 空输入目录 | `status=insufficient_evidence`，写合法骨架，退出码 0 |
| 缺 case.json | `status=insufficient_evidence`，`errors` 记 `case_json_missing` |
| 坏 JSON / 坏编码 | `status=input_error`，`errors` 记原因，继续处理其余材料 |
| 单文件 >2MB | 跳过并记入 `degradations` |
| 加密 PDF / 扫描件 / 图片表格 / 乱码字体 | `limitations` 分别标 `encrypted`/`scanned`/`image_table`/`garbled_font` |
| 缺软件（OCR 等） | 标 `missing_software`，用 pdf-text-tool 可用部分，降级 partial |
| 仓库不可访问/依赖冲突/算力不足/数据需申请/评价脚本缺失/结果对不上 | 记入 `pending_human`，写明原因与接管位置 |
| 写盘失败 | 降级为最小合法产物（至少 case_id + status + limitations），不崩溃 |

任何中途异常都不许留空产物：骨架已在阶段 0 落盘，异常只做增量标注。

## 4. 交付前命令

```bash
python3 -B scripts/bootstrap.py --help
python3 -B scripts/evidence.py --help
python3 -B scripts/verify.py --help
python3 -B scripts/selftest.py
python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
```

最后一条退出码必须为 0；`selftest.py` 退出码必须为 0。

## 5. 诚实边界

- 组织方合成试验不是原作者代码、物理实验或全量 PMLB 复现，报告不得如此声称。
- 不虚构引用、DOI、数值、运行日志或评测分数。
- 正式测试案例、白板、测评结果由平台提供；本包不携带任何预制答案或正式测试产物。
