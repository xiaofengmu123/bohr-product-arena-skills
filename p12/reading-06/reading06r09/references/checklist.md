# 复现闭环规则与检查清单

本文件是 SKILL.md 第 4–6 节的执行细则，供 Agent 与评审者对照。

## 1. 复现闭环七环节

每个环节产出可回到原文的产物；无法产出的环节写 `not_reported`，不得留空冒充完成。

| 环节 | 最小产物 | 证据要求 |
|---|---|---|
| 材料定位 | 代码仓/数据/许可证 URL+版本+commit | 每项 locator+quote，缺失项记 `not_reported` |
| 环境配置 | 依赖版本、硬件/驱动、随机种子、系统设置 | 与论文声明逐项比对，不一致处标 `source_conflict` |
| 参数复原 | 关键参数表，标注依据 | 分三类：论文给出 / 代码推断 / 自设，各附证据 |
| 代码运行 | 实际命令+日志+退出码 | 记录真实运行；不可运行写 `limitations`，不伪造 |
| 结果比较 | 指标/曲线/表对齐，容差与口径 | 数值波动 vs 方法性差异要分开 |
| 差异归因 | 环境/数据/实现/描述不足逐条归因 | 归因条目对应证据 locator |
| 复现结论 | 可复现/部分复现/不可复现分级 | 结论分级与依据链接，不得只写结论 |

## 2. 参数分类规则

- `paper`：正文、附录、补充材料明确给出取值。
- `code`：由代码默认值或调用点推断，注明文件与行号。
- `self_set`：材料未给出而自行设定，写入 `uncertainty.low_confidence` 或 `pending_human`。
- 同一参数出现两个以上来源且不一致：全部登记，标 `source_conflict`，不静默择一。

## 3. 字段状态四态

- `reported`：有 locator + 逐字 quote。
- `not_reported`：材料未给出，写入 `uncertainty.not_reported`。
- `source_conflict`：多来源冲突，写入 `uncertainty.conflicts`。
- `extraction_failed`：因扫描件/乱码/加密无法提取，写入 `limitations`。

## 4. 异常降级对照

| 场景 | status | 附加字段 |
|---|---|---|
| 空输入 / 无材料 | `insufficient_evidence` | `uncertainty.not_reported` 列缺口 |
| 坏 JSON / 坏编码 | `partial` 或 `input_error` | `errors`/`degradations` 记录，继续处理其余 |
| 加密 PDF / 扫描件 / 图片表 / 乱码 | `partial` | `limitations`（encrypted/scanned/image_table/garbled_font） |
| 缺 OCR / 代码不可运行 / 数据需申请 | `partial` | `limitations`/`pending_human`，可运行部分照常给 |
| 写盘失败 | 最小合法产物 | case_id + status + limitations |

## 5. 交付前运行稳定性验证

```bash
python3 -B scripts/bootstrap.py --help          # 退出码 0
python3 -B scripts/evidence.py --help           # 退出码 0
python3 -B scripts/selftest.py --help           # 退出码 0
python3 -B scripts/bootstrap.py --input /input --output /app/output --work /app/work
python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json
```

空输入、坏 JSON、缺输入三种情况各跑一次，均应得到合法 result.json 且不崩溃。
