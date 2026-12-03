# 输入/输出契约与字段定义

本 Skill 的契约分两层：运行时案例自带契约（`/input/case.json` 的
`output_contract`）与 Skill 固定契约。二者合并写入 `/app/output/result.json`。

## 输入发现规则

- 输入目录默认 `/input`（可用 `--input` 覆盖），不假设固定文件名。
- 依次识别：`case.json`（案例与 `output_contract`）、`task.md`（任务说明）、
  其余 `.md/.txt/.json/.csv/.tsv/.xml/.html/.yaml/.bib/.tex/.log` 视为材料。
- 单文件大小上限默认 2MB（`--max-file-mb`），超限跳过并记入 `degradations`。
- 文本读取顺序：`utf-8-sig` → `utf-8` → `gb18030` → `utf-8` 容错替换；
  BOM、坏编码、坏 JSON 均降级处理，不中断整体流程。

## result.json 字段

| 字段 | 类型 | 来源 | 说明 |
|---|---|---|---|
| `case_id` | string | 必填 | 优先取 case.json 的 id/case_id/challenge_id，否则回退 |
| `status` | string | 必填 | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `output_contract` 声明字段 | 按契约 | 回填 | 全部键原样回填，缺值 `null`/`[]`，不改名不删键 |
| `artifacts` | object | 必填 | 产物名 → 相对 `/app/output` 的路径 |
| `evidence_map` | array | 必填 | 逐条证据（id/locator/quote），并落盘为 evidence_map.json |
| `products` | array | 默认 | 产物文件相对路径列表（无契约时自动补齐） |
| `sources` | array | 必填 | 每个来源的 id/path/type/encoding/size/issue |
| `uncertainty` | array | 必填 | 冲突、未决项，附 kind 与说明 |
| `change_log` | array | 必填 | `{ts, event}` 增量记录（骨架→抽取→定稿） |
| `pending_human` | array | 建议 | 需人工复核的缺口 |
| `errors` | array | 建议 | 读取/解析错误 |
| `degradations` | array | 建议 | 降级处理记录 |
| `runtime` | object | 建议 | start_utc / duration_s / python / seed |

## output_contract 回填规则

- `output_contract` 不存在 → 使用默认字段 `products`、`evidence_map`、`sources`。
- 为 JSON-Schema 风格对象 → 按 `properties` 逐键回填（array→`[]`、object→`{}`、
  enum/其他→`null`）。
- 为平铺 dict → 逐键回填；为字段名列表 → 每项回填 `null`。

## 证据条目字段（evidence_map.json）

- 句级候选 `items`：`{id, source, locator, sentence_index, quote, numbers, units,
  claim, status, confidence, conflict}`。
- 键值候选 `kv_items`：`{id, source, locator, metric, value, quote, numbers,
  status, conflict}`。
- `conflicts`：按规范化指标名分组后数值不一致的分组，供人工复核。
- `quote` 为逐字原文（截断 400 字），`locator` 为材料相对路径 + 句序号，
  可回到原文核对。`status` 初值为 `candidate`，由模型补写 `claim`/`confidence`。

## 状态判定

1. 输入目录为空 → `insufficient_evidence`；
2. 无证据候选且无可读材料 → 有 errors 记 `input_error`，否则 `insufficient_evidence`；
3. 无证据候选但有材料已读 → `insufficient_evidence`；
4. 有证据候选但存在降级/跳过 → `partial`；
5. 有证据候选且无降级 → `ok`。

## 确定性

- 无随机数；固定遍历顺序；`--seed` 仅写入 runtime 用于记录。
- 同一输入重复运行，除时间戳外产物内容一致。
