# result.json 契约与校验清单

本文件规定 result.json 的字段语义、output_contract 回填规则与交付前校验项。

## 1. output_contract 回填（硬约束）

`case.json` 中的 `output_contract` 形态不定（dict / list of str / list of dict，可能
嵌套在 `task` 或其它节点下）。回填规则：

1. 递归搜索键名匹配 `output_contract|outputContract|output_schema` 的节点。
2. dict 形态：每个键都必须在 result.json 出现；值按类型给默认
   （有 `default` 用之，`type=array` 用 `[]`，`type=object` 用 `{}`，其余 `null`）。
3. list of str：每项作为字段名，默认 `null`。
4. list of dict：取 `name/path/key/field` 之一作为字段名，默认 `null`。
5. 合并阶段按键名语义映射到真实产物：
   - 含 `svg` → `figure.svg`；含 `png` → `figure.png`；含 `pdf` → `figure.pdf`
   - 含 `csv` 或 `data` → `recovered_data.csv`；含 `curve`/`plot` → 曲线对象数组
   - 其余键保留默认 `null`，绝不删除、绝不改名。

违背上述任一规则的提交视为「契约不完整」。

## 2. 字段语义

| 字段 | 必填 | 语义 |
|-|-|-|
| `case_id` | 是 | 案例标识，缺失填 `unknown` |
| `status` | 是 | `complete` / `partial` / `failed`，诚实反映完成度 |
| `primary_outputs` | 是 | 主产物路径与类型 |
| `editable_source_files` | 是 | 可编辑源文件（SVG 标 `layers`/`editable_text`） |
| `export_files` | 是 | PNG/PDF 导出件，含 format 与生成工具/失败原因 |
| `recovered_data_files` | 是 | 数据 CSV/JSON 路径 |
| `curves` | 是 | 每条曲线的像素点、数据点、颜色、覆盖率、多值标记 |
| `calibration` | 是 | 坐标框、刻度、limits、scales、`calibrated/relative` |
| `provenance` | 是 | 图元↔证据互指（element/evidence_id/source_ref/mapping） |
| `evidence_map` | 是 | 每条含 `locator` + `quote` + `basis` + `maps_to` |
| `sources` | 是 | 用到的材料与用途 |
| `uncertainty` | 是 | 已知限制，逐项给 reason/impact/mitigation |
| `pending_human` | 是 | 需人工确认项 |
| `errors` / `degradations` | 是 | 错误与降级记录 |
| `change_log` | 是 | 时间序操作记录（含 scaffold/merge 里程碑） |
| `runtime` | 是 | 起止时间等运行信息 |

## 3. 证据溯源五态

`evidence_map[].status` 取值：`confirmed`（像素/文字直接支持）、`inferred`（合理推断，
notes 写推理）、`pending_human`（需人工）、`conflict`（两来源不一致都记录）、
`not_reported`（材料未记载，用于显式负向核验）。

图片来源的 `quote` 为确定性像素描述（如「连通域 595 像素，颜色 #dc2828」），
`basis="pixels"`；文字来源的 `quote` 为逐字原文，`basis="text"`。

## 4. 交付前校验（validate 执行项）

- result.json 可解析；`case_id`/`status` 非空；标准字段齐全。
- output_contract 全部键均已回填。
- `editable_source_files`/`export_files` 指向的文件存在；SVG 可被 XML 解析；
  PNG 以 `\x89PNG` 开头；PDF 以 `%PDF-` 开头。
- `evidence_map` 每条含 `locator` 与 `quote`，缺任一者判 error。
- 曲线质量门：点数 ≥20、覆盖率 ≥0.8；不达标记 warning 并写入 uncertainty。
- `change_log` 非空（至少含 scaffold 与 merge 两条）。
