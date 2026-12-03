# result.json 契约与字段语义

## 1. 必填输出

`/app/output/result.json` 必须存在、可被 JSON 解析，且至少包含：

- `case_id`：来自 `/input/case.json` 的 `case_id`/`id`/`challenge_id`，缺省填 `"unknown"`。
- `status`：`complete | partial | failed | insufficient_evidence | input_error`。
- 题目 `output_contract` 中的**全部字段**：脚本 `scaffold` 会把该契约原样回填
  （list-of-str / dict 两种形态都支持），未知键不删除、不改名。
- 本包增补字段：`primary_outputs`、`editable_source_files`、`export_files`、
  `provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、
  `errors`、`degradations`、`change_log`、`runtime`。

## 2. 字段语义

| 字段 | 语义 |
|---|---|
| `editable_source_files` | 可编辑源文件（`.svg`），含 `path / kind / editable_text` |
| `export_files` | 导出件（`.png/.pdf`），含 `path / format / width_px / height_px / tool / status` |
| `provenance` | 每条图元/编辑与来源的对应（element / kind / source_ref / version / confirmed） |
| `evidence_map` | 关键结论/数值的逐字证据（locator + quote + status + maps_to） |
| `sources` | 实际用到的材料（ref / path / used_for） |
| `uncertainty` | 未决点（item / reason / impact / mitigation） |
| `change_log` | 每次落盘/修改的时间、动作、细节 |
| `errors` / `degradations` | 硬错误与降级项，不得静默清空 |

各数组为空时，必须在对应字段或 `uncertainty` 中说明原因。

## 3. status 判定（诚实，不冒充完成）

- `complete`：所有必填字段齐备，产物存在且可打开，无未决硬伤。
- `partial`：已有可用产物，但存在导出失败 / 缺材料 / 待人工复核点。
- `failed`：无法产出主产物，但 result.json 本身仍要合法落盘。
- `insufficient_evidence`：材料不足以支持本次修改，不编造。
- `input_error`：case.json 缺失/坏 JSON 且无法恢复。

## 4. 产物可打开性

- SVG 能被 XML 解析器解析；PNG 头为 `\x89PNG`；PDF 以 `%PDF-` 开头。
- 导出工具缺失时，保留 SVG 源文件，`export_files` 记 `status=failed + reason`，
  并把限制写入 `uncertainty`，不得伪造 PNG/PDF。

## 5. 校验命令

```bash
python scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

退出码 0 = 无错误；1 = 存在硬错误（字段缺失 / 产物缺失 / 格式无效）。
