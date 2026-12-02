# 字段级契约与复现/降级规范（contract_notes）

> 运行时权威契约是 `/input/case.json` 的 `output_contract` 与 `case_id`；本文件是
> 交付内部规范。字段名以 case.json 为准：不改名、不删未知键、缺值写 `null`/`[]`。

## 1. 输入契约

- 输入目录 `/input`：`case.json`（含 `case_id`、`task_instruction`、`output_contract`，
  可能含 `data_dictionary`）、`task.md`、材料（csv/tsv/json/sqlite/db/xlsx/xls/docx/pdf）。
- 工作目录 `/app/work`，产物目录 `/app/output`。
- 预算：64 次模型请求 / 900 秒 / 16384 tokens 每次回复；不联网。
- 脚本只依赖 Python 标准库（确定性）；运行时若可用 scientific-python（numpy/scipy/
  pandas/matplotlib），优先用于交叉核对 p 值与正态性，脚本计算是确定性兜底。

## 2. 输出契约（result.json）

`/app/output/result.json` 的顶层字段构成：

```text
case_id                                # 从 case.json 原样复制，缺失写 "unknown-case"
<output_contract 的全部字段逐键回填>      # dict 键 / list 项 / {name:...} 的字段名
status                                 # ok | partial | insufficient_evidence | input_error
sources[]                              # {source_id, path, kind, rel_path}
uncertainty[]                          # 不确定项与缺口
change_log[]                           # {id, time, action, before, after, reason}
errors[] / degradations[] / pending_human[]   # 诊断信息（附加，不冲突）
runtime{}                              # {skill_version, task, steps, tools, elapsed_ms, generated_at}
```

- 契约缺失或不可解析时，用默认业务字段 `result/quality/descriptive/inferential/effects/
  interpretation` 回填，并在 `degradations` 说明。
- 主产物（可编辑、可复现）：`cleaned/*.csv`、`analysis_report.md`、`figures/*.svg`、
  `quality_checks.json`、`analysis_code.py`。图表给可编辑 SVG；若环境可渲染，再补真实
  PNG/PDF 预览。

## 3. status 判定

| status | 条件 |
|---|---|
| ok | 分析完成、result.json 含全部契约字段、无阻断错误 |
| partial | 有结果但存在缺口/降级/未完成解释 |
| insufficient_evidence | 无可用表格数据、材料不足以回答任务 |
| input_error | case.json 缺失/坏 JSON、输入契约损坏 |

- 退出码恒 0：任何异常都写合法 result.json，不崩溃、不零产物。

## 4. 复现要求

- 统计计算无随机数，同输入同输出；若有采样/置换须固定随机种子并记录。
- 每个关键数值可追溯：数据文件 → 清洗规则 → 代码 → 输出；证据映射写
  `sources` + locator（如 `iris.csv::col=sepal_length`）。
- 中间结果（cleaned CSV、analysis.json、state.json）保留在 `/app/work`；主产物在
  `/app/output`。

## 5. 降级策略（诚实优先）

| 场景 | 处置 |
|---|---|
| 缺数据文件 | `insufficient_evidence` + uncertainty 列出缺口 |
| 坏 JSON / 坏编码 | 捕获并记 errors/degradations，继续处理其余材料 |
| 组内方差为 0 / n<2 | 该检验标 `不适用`，不给 p 值 |
| 缺失比例过高 | 报告比例，不默认填充，说明影响 |
| 字段单位不明 | 标 `unit_unknown`，不猜单位 |
| scipy 不可用 | 用脚本内置 Shapiro-Francia 近似 + 正态近似 p，标注口径 |
| 写盘失败 | 降级到最小合法 result.json |

## 6. 评分维度映射（自检锚点）

- 完成度：清洗→描述→推断→效应量→CI→解释 全链路是否跑通；
- 正确性：统计量/自由度/p/效应量/CI 数值与口径是否正确；
- 完整性：缺失/异常/重复/假设/图表/代码/数据库字段七类是否覆盖；
- 可核验：数据来源、清洗规则、代码、随机种子、日志、中间结果能否复算；
- 可靠性：空输入/坏 JSON/单位不明/方差为零/非正态是否稳定处置且诚实标注。

## 7. 最小调用示例（示意，非正式案例结果）

```bash
cd /skills/weekly-skill
python scripts/main.py init --input /input --work /app/work --output /app/output
python scripts/main.py survey
python scripts/main.py inspect
python scripts/main.py analyze --input /input --work /app/work --output /app/output
python scripts/main.py build  --input /input --work /app/work --output /app/output
python scripts/main.py selfcheck
```

示意输出（标注为示例，非正式案例）：

```text
{"stage":"analyze","tables":1,"figures":2,"status":"ok"}
```

正式数字以 3 个固定案例的实际输入为准，本 Skill 不携带任何预生成答案。
