# 契约与复核清单

本文件定义 `result.json` 的字段语义与自检规则，供交付前逐项核对。

## 1. result.json 字段语义

| 字段 | 语义 | 缺失/为空的处理 |
|-|-|-|
| `case_id` | 案例标识，从 case.json 的 case_id/id/challenge_id 或 task.md 抽取 | 填 `unknown`，不静默省略 |
| `status` | `complete`/`partial`/`failed`/`insufficient_evidence`/`input_error` | 必须出现且诚实 |
| `primary_outputs` | 主产物清单（figure.svg 及可解析性统计） | 空数组时在 uncertainty 说明 |
| `editable_source_files` | 可编辑源文件（svg，layers=true，editable_text=true） | 无源文件则空数组并说明 |
| `export_files` | PNG/PDF 导出记录，每项含 status/tool/font_check/note | 导出失败记 `failed+reason`，不伪造 |
| `provenance` | 图元→证据映射（element/kind/evidence_id/source_ref/mapping/confirmed） | 每条须能指回 evidence_map |
| `evidence_map` | 逐行证据，每条必须含 `locator`（文件:行号）与逐字 `quote` | 缺 locator 或 quote 直接判错 |
| `sources` | 用到的材料及其用途 | 未用材料不列入 |
| `uncertainty` | 不确定项（缺误差列、误差类型未标明等）及影响与缓解 | 有开放问题必须写入 |
| `pending_human` | 需人工确认的事项 | 无则空数组 |
| `errors` / `degradations` | 运行错误与降级（坏 JSON、超限文件、缺失渲染器等） | 逐条记录，不吞错 |
| `change_log` | 时间戳 + action + detail 的增量改动记录 | 至少含 scaffold 一条 |
| `intermediate_artifacts` | plan.json / figure_model.json / evidence_map.json 的位置 | 三者均应产出 |
| `robustness` | 降级等级、护栏、恢复动作、违规清单（本版强化字段） | 必须含 degradation_level |
| `runtime` | started_at、case_keys、材料数、行数等运行事实 | 不写评测分数 |

## 2. output_contract 回填规则

- 从 case.json 读 `output_contract`：list 时为必需字段名；dict 时取 `fields/required/mandatory`，其余键原样并入；string 时作为字段名。
- 要求字段全部回填：已有保留，缺失给 `null`（数组型给 `[]`），**不改名、不删未知键**。
- `result.json` 同时保留本包增补字段，形成超集；空数组字段在 uncertainty 注明原因。

## 3. 产物可打开性

- SVG：`xml.etree.ElementTree` 可解析；含 `<g id=...>` 分层与 `data-evidence-id`。
- PDF：以 `%PDF-` 魔数开头（导出后校验，失败则 status=failed 并记录）。
- PNG：以 `\x89PNG` 魔数开头；存在且与 SVG 声明尺寸一致。

## 4. 证据闭环（评分硬门槛）

1. `evidence_map[i].locator` 与 `quote` 均非空；`quote` 是原始逐字行（或 JSON 字段原文），不是 paraphrase。
2. `provenance[i].evidence_id` 在 `evidence_map` 中存在，`element` 与 SVG 图元对应。
3. SVG 中每个 `data-evidence-id` 都能在 `evidence_map` 找到，反之亦然。
4. `error_type`（sd/sem/ci/unspecified/not_reported）来自来源列名或原文，不靠猜。

## 5. 交付前命令

```bash
python -B scripts/selftest.py                      # 自检，退出码 0
python scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

自检覆盖：正常案例、空输入、坏 case.json、坏材料 JSON、超大文件、缺误差/n 列、缺 case.json、坏编码、内嵌数据、缺参数共十类，均须不崩溃且诚实落盘。
