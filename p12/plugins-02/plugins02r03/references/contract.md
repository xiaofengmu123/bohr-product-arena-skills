# 输入/输出契约与场景字段规范

## 1. 输入契约

- 输入根目录默认 `/input`，输出根目录默认 `/app/output`，工作目录默认 `/app/work`；均可通过 `--input/--output/--work` 覆盖。
- 必须存在的参考文件：`/input/case.json`、`/input/task.md`。二者缺失不报错，按"材料不足"降级。
- 协作材料可位于输入目录任意子目录，扩展名识别 `json/jsonl/csv/tsv/md/txt/yaml/yml`。
- 单文件 2MB 上限：超限跳过并写入 `degradations`，不中断处理。
- 编码降级顺序：`utf-8-sig → utf-8 → gb18030 → latin-1`；坏 JSON 退化为 JSONL 逐行解析。
- `case.json` 中的契约键按优先级读取：`output_contract → outputContract → output → contract → result_schema`。

## 2. 输出契约（result.json）

必含键：

| 键 | 类型 | 说明 |
| --- | --- | --- |
| `case_id` | string | 案例标识，取不到为 `unknown` |
| `status` | string | `ok / partial / insufficient_evidence / input_error` |
| `scenario` | string | 场景名 |
| `deliverables` | array | `[{name, path, format}]` |
| `sources` | array | 输入文件清单 |
| `evidence` | array | `[{path, role, locator, quote}]` |
| `uncertainty` | array | 不确定/冲突项 |
| `pending_human` | array | 需人工决定项 |
| `errors` | array | 解析/运行错误 |
| `degradations` | array | 降级记录 |
| `change_log` | array | 步骤时间戳 |
| `runtime` | object | 起止与耗时 |
| `<contract 字段>` | 任意 | `output_contract` 全部键原样回填，缺值 `null` |

`status` 判定：

- 无材料：`insufficient_evidence`。
- 有错误且无产物：`input_error`。
- 有降级或待人工决定：`partial`。
- 否则：`ok`。

## 3. 场景识别规则

- **screening_merge**：至少两个独立筛选来源（两个文件，或一个文件内两个决策列），且记录含文献标识键与决策键。
- **figure_verification**：记录含 `figure/fig/panel` 等图键，且含 `source_image/crop/region/annotation` 等对应键。
- **general_handoff**：以上均不满足时兜底。

信号词表（键名归一化匹配）：文献标识 `article_id/ref_id/paper_id/record_id/编号/文献编号/title/标题/abstract/摘要`；决策 `include/exclude/decision/eligible/纳入/排除/留用/筛选/结论`；理由 `reason/note/rationale/理由/说明/备注/原因`；配图 `figure/fig/panel/source_image/original_image/crop/region/roi/annotation/图/原图/裁剪/配图/切片/标注`。

## 4. 场景 A：文献筛选合并

- 输入：每位研究者的 `{article_id, decision, reason}` 记录（可多文件、多列或嵌套 JSON）。
- 输出：
  - `merged_screening.csv`：`article_id, title, abstract, <研究者>_decision, <研究者>_reason, agreement, final_decision, final_note`。
  - `disagreements.csv` / `disagreements.md`：仅意见不一致文章。
  - `screening_report.md`：总数、一致/不一致/单方评审计数。
- 决策归一化：`include` 类与 `exclude` 类；无法归一化的记入 `uncertainty`。

## 5. 场景 B：配图核对

- 输入：`{figure_id, caption, source_image, crop, annotation}` 记录。
- 输出：`figure_map.json`（逐图对应关系）、`figure_verification.md`（人类可读核对表）。
- 裁剪区域解析：支持 `dict{x,y,w,h}`、四元列表、`x=..,y=..,w=..,h=..` 与逗号分隔四数。

## 6. 场景 C：一般交接

- 输出：`handoff_report.md`（材料清单与说明）+ `evidence_map.json`（证据溯源）。
- `pending_human` 提示"未识别协作场景，需人工确认"。

## 7. 证据溯源

- `locator`：表格为 `文件名#列@行`；JSON 为 `文件名|$.path[0]`；文本为 `文件名#L行号`。
- `quote`：源文件逐字片段，超 300 字符截断并加 `…`。
- 冲突处理：同一指标两个来源不一致时均记录，并在 `uncertainty` 标 `source_conflict`。
