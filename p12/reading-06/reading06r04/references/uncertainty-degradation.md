# 降级与不确定性显式化规则

本包的重点变体：**limitations / uncertainty 显式化，缺数据不编造**。下面是判定规则，供阶段 2/3 逐字段套用。

## 1. 字段四态模型

每个 `output_contract` 字段在填值后必须落到四态之一，并同步写入 `uncertainty` 或 `limitations`：

| 状态 | 含义 | 写入位置 | 值填什么 |
|---|---|---|---|
| `reported` | 材料明确给出，且有逐字依据 | `sources` + `evidence_map` | 实际值（数值/文本/结构） |
| `not_reported` | 材料确实没有给出 | `uncertainty.not_reported` | `null` |
| `source_conflict` | 多来源不一致 | `uncertainty.conflicts`（两项都记录） | 两值都保留，附说明 |
| `extraction_failed` | 材料有但读不出（扫描、乱码、加密） | `limitations` | `null`，附原因 |

禁止的第四种可能——"猜一个看起来对的值"——一律不允许。无法判断就写 `not_reported` 或 `pending_human`，不写成事实。

## 2. 降级决策表（status 判定）

| 场景 | status | 必填字段 |
|---|---|---|
| 输入目录为空 | `insufficient_evidence` | `uncertainty.not_reported` + `limitations` |
| case.json 缺失（但 /input 有其他文件） | `input_error` | `errors` |
| case.json 坏 JSON / 非对象 | `input_error` | `errors`（含异常信息） |
| case.json 正常但无科研材料 | `insufficient_evidence` | `not_reported` 列出缺口 |
| 材料齐全、字段全部有据、无未决项 | `ok` | `sources` 非空 |
| 有结论但存在缺口/低置信/需人工 | `partial` | `uncertainty` + `pending_human` |
| 缺 OCR/缺软件但用可用部分完成 | `partial` | `limitations`（`missing_software`） |

## 3. limitations 词汇（统一、可机器检索）

- `encrypted`：加密 PDF，无法提取文字层
- `scanned`：无文字层扫描件，需 OCR
- `image_table`：图片型表格，无法按行列取值
- `garbled_font`：字体/编码乱码
- `missing_software`：OCR/编译/渲染工具不可用
- `oversize`：单文件 >2MB 被跳过
- `repo_unreachable` / `dep_conflict` / `compute_insufficient` / `data_gated` / `eval_script_missing` / `result_mismatch`：复现场景专用

每个 limitation 项建议形如 `{"code": "...", "item": "...", "detail": "...", "human_handoff": "..."}`，`human_handoff` 写清人工接管位置。

## 4. 复现结论分级（reproduction.conclusion）

- `reproducible`：关键指标落在事前声明的容差内，且材料/参数/环境/命令齐全。
- `partially_reproducible`：部分指标落在容差内，其余有明确缺口或无法比较。
- `not_reproducible`：有证据表明复现失败且已排除环境/数据/实现等可归因原因，或结果显著超出容差且无法归因。
- `insufficient_evidence`：缺原始数据/仓库/评价脚本，无法执行或无法判断。

**不得**在未实际运行代码时给出 `reproducible`/`not_reproducible`；未运行只能给 `insufficient_evidence` 或 `partial`，并把缺口写入 `pending_human`。

## 5. 不编造红线（逐条自查）

- [ ] 数值、表格单元格、参数默认值只能来自材料逐字片段，不凭空补值。
- [ ] 未运行的代码不写"已运行"；没有的日志不写"日志显示"。
- [ ] 复现运行只记录真实环境、命令、原始输出与偏差；禁止伪造基准分数、白板或运行结果。
- [ ] 领域标签、文件名、材料标签不是事实依据；以实际读到的内容为准。
- [ ] 冲突值全部保留并标 `source_conflict`，不静默择一。
- [ ] 拿不准的结论用 `low_confidence` 标明原因（材料模糊、OCR 噪声、单一来源等），不升格为确定事实。
