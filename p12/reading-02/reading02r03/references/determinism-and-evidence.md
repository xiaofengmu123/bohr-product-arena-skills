# 确定性与证据规则

## 1. 确定性保证（本版重点设计）

同一输入两次运行必须得到字节级一致的产物。落实方式：

1. JSON 统一以 `sort_keys=True, ensure_ascii=False, indent=2` 序列化，末尾单个换行；
2. `change_log` 只记 `step`（整数序号）与 `digest`（内容 sha256），**不记墙钟时间**；
   墙钟耗时由评测平台独立记录，不进入产物，因此重复运行不产生漂移；
3. 文件发现按路径排序（`sorted(rglob)`），键名排序输出，不引入随机成分；
4. 标定使用普通最小二乘（确定性），无随机初始化、无采样抖动；
5. `calibration.py`、`main.py`、`selftest.py` 均无随机数、无 `datetime.now()`。

交付前用 `python3 -B scripts/selftest.py` 验证第 6 项“重复运行字节一致”。

## 2. 证据溯源规则（locator + quote）

- 每个关键数值/结论必须有 `locator`（页码/区块/图元/表单元格）与 `quote`（逐字原文）。
- 无法逐字给出时：该条 `quote=null`，并把缺口记入 `uncertainty.not_reported` 或
  `uncertainty.low_confidence`，注明原因，不得自造原文。
- 冲突来源：两条都记，指标列入 `uncertainty.conflicts`，标 `source_conflict`，不静默择一。
- 四态标记：`reported`（有证据）/ `not_reported`（材料未给）/ `source_conflict`
  （多源不一致）/ `extraction_failed`（读取失败）。所有结论的 `basis` 用
  `read`（图中直接可读）/ `inferred`（合理推断）/ `unknown`（无法确定）区分。

## 3. 诚实降级与 limitations

| 场景 | 处置 |
|---|---|
| 缺输入目录 / 空输入 | `input_error` / `insufficient_evidence`，写合法 result.json，退出码 0 |
| case.json 坏 JSON / 坏编码 | 捕获记入 `errors`，`input_error`，继续写骨架 |
| 缺 `output_contract` | 缺省契约 `{"answer": null}`，记入 `limitations` |
| 图像无刻度 / 被裁剪 / 图例缺失 / 单位不明 / 过曝 / 曲线重叠 | 对应元素写入 `uncertainty` 与 `limitations`，标 `not_reported` 或 `low_confidence`，不猜补 |
| 图注提到但未给像素 | 列入 `elements.missing_elements` 或 `uncertainty.gaps`，明确为缺口，不构造、不当作隐藏任务补齐 |
| 标定 r²<0.999 或最大相对误差 >5% | 该轴 `valid=false`，不用于正式读数，标 `low_confidence` |
| 缺软件（如 OCR 不可用） | 标 `missing_software`，用可用部分，降级为 `partial` |
| 写盘失败 | 降级为最小合法产物（至少 `case_id` + `status` + `limitations`），不崩溃 |

任何中途异常都不许留下空产物：`bootstrap` 在前 3 分钟先落盘骨架，之后只做增量改进。

## 4. 自检清单（交付前逐条勾选，脚本在 `scripts/selftest.py`）

- [ ] SKILL.md 含 name / description / version frontmatter
- [ ] `main.py --help`、`calibration.py --help`、`selftest.py --help` 各退出码 0
- [ ] 空输入降级为 `insufficient_evidence` 且退出码 0
- [ ] 坏 case.json 降级为 `input_error` 且退出码 0
- [ ] 缺输入目录降级为 `input_error` 且退出码 0
- [ ] bootstrap 与 finalize 重复运行字节级一致（确定性）
- [ ] 标定能由线性 + 对数轴刻度恢复已知数据点，且重复运行一致
- [ ] verify 对合法产物退出 0，对缺字段产物退出非 0
- [ ] 文件数 ≤14、总体积 ≤1.2MB、main.py <30KB、单文件 ≤500KB
- [ ] result.json 含 case_id、status、全部 output_contract 字段、sources、uncertainty、pending_human、change_log
- [ ] 每个数值/结论有 locator + 逐字 quote；未报告/冲突/低置信分别入列
- [ ] limitations 如实标注，未编造任何软件状态或科学数据
