# 输出契约与降级矩阵

本文件定义 `result.json` 的完整 schema、字段状态机与降级规则，是 `verify.py` 校验规则的书面来源。

## 1. result.json 顶层 schema

| 字段 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 取自 case.json 的 `case_id`/`id`/`caseId`，缺失时 `"unknown"` |
| `status` | string | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `{output_contract 全部字段}` | 任意 | 顶层级联，键名原样保留；缺值 `null`，数组 `[]`，对象 `{}` |
| `field_states` | object | 逐字段：`state`/`value_type`/`locators`/`quotes`/`note`，键集合与契约严格一致 |
| `sources` | array | 每项 `locator`（必填）+ `quote`（逐字），可选 `page`/`type`/`normalized` |
| `uncertainty` | object | `not_reported` / `conflicts` / `low_confidence` 三个数组 |
| `pending_human` | array | 人工接管位置（页码/区块/原因） |
| `errors` / `degradations` / `limitations` | array | 异常、降级、限制记录 |
| `change_log` | array | 每次落盘一条：`t`/`action`/`field`/`status`/`detail`，首条 `init` |
| `runtime` | object | `budget_seconds:900`、`model_requests:64`、起止时间 |

`field_states` 是契约完整性的机检通道：`verify.py` 检查「顶层契约键无缺失」「field_states 无契约外键」「每字段有合法状态」三者同时成立，缺失、改名、多余都会被判定为错误。

## 2. 字段状态机

```
pending ──有值+证据──▶ reported
pending ──材料未提──▶ not_reported
pending ──两源冲突──▶ source_conflict
pending ──读不出────▶ extraction_failed
```

- 最终交付前不允许残留 `pending`。
- `reported` 必须同时满足：值非 null + 至少一条 locator + 至少一条 quote。
- `source_conflict` 必须保留 ≥2 条 quote，两条都进 `sources`，并在 `report.md` 说明分歧。
- 状态变更只能通过 `bootstrap.py --record`（自动写 change_log）或等价的手工编辑 + 手工补 change_log；脚本是首选，保证 JSON 合法与日志一致。

## 3. status 判定

| 情形 | status | 附加标记 |
|-|-|-|
| 全部契约字段 reported 且 verify 通过 | `ok` | 无 |
| 有部分字段 reported，其余诚实标注 | `partial` | limitations 说明缺口 |
| 无 PDF/图片/文本材料，或材料不足以回答任何字段 | `insufficient_evidence` | `uncertainty.not_reported` 列缺口 |
| case.json 缺失或坏 JSON、坏编码 | `input_error` | `errors` + `limitations=case_json_unavailable` |

## 4. 降级矩阵

| 异常 | 识别方式 | 处置 | 记录 |
|-|-|-|-|
| 空输入目录 | manifest.files 为空 | status=insufficient_evidence，仍写合法骨架 | `limitations=empty_input` |
| 坏 JSON / 坏编码 | 解析或解码失败 | 继续处理其余材料，骨架降级 input_error | `errors` + `degradations` |
| 单文件 >2MB | 文件大小检查 | 跳过该文件 | `degradations.oversized` |
| 加密 PDF | 提取无文本且报权限 | 标出页面，不猜测补齐 | `limitations=encrypted` + `pending_human` |
| 无文字层扫描件 | 无文本块 | pdf-render + ocr，块标 `source=ocr` | `limitations=scanned` |
| 图片型表格 | 表格区为图像无文字层 | 保留图像位置，标人工接管 | `limitations=image_table` + `pending_human` |
| 乱码字体 | 提取文本含大量替换符 | 保留原始字节位置，不强行转写 | `limitations=garbled_font` |
| 页码错乱 | 页号与物理页不一致 | 记录物理页与标注页对应关系 | `limitations=page_number_mismatch` |
| 缺软件（ocr-tool 等） | 工具不可用 | 用 pdf-text-tool 可用部分，降级 partial | `limitations=missing_software` |
| 写盘失败 | 异常捕获 | 降级为最小合法产物（case_id+status+limitations） | `errors` |

## 5. verify 检查项

`verify.py` 对 result.json 做以下结构检查（E=错误使退出码非 0，W=警告不阻断）：

- E：result 是否合法 JSON 对象、是否含全部必需顶层字段。
- E：`status`、`case_id`、字段状态是否合法，case_id 是否与 case.json 一致。
- E：契约字段是否在 result 顶层级联、field_states 是否与契约键集合一致（无缺无多）。
- E/W：`reported` 字段是否有值+证据；`source_conflict` 是否 ≥2 quote。
- E：sources 每项是否有 locator；uncertainty 三数组是否齐全。
- E：change_log 是否非空、首条 init、时间戳单调。
- `--selftest`：在临时目录实际运行空输入、坏 JSON、缺 case.json、正常输入四路，跑通 bootstrap/layout/record/verify 全链路，退出码 0 才算通过。

## 6. 其他可编辑产物

除 result.json 外按需产出（非硬性）：`report.md`（人类可读摘要与冲突说明）、`full_text.md`（阅读顺序正文）、`structure.json`（章节/表格/公式/图表结构）、`/app/work/blocks_out.jsonl`（带 locator 的归一化块）。这些产物必须与 result.json 的证据一致；任何后续手工修改 result.json 都要同步补 change_log。
