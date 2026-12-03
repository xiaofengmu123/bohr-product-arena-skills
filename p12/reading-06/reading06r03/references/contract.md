# result.json 契约与状态语义

## 顶层字段

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 案例标识；缺失时由脚本生成 `case-<sha256前12>` |
| `status` | string | 见下方状态语义 |
| `answer`（或契约字段） | any | case.json `output_contract` 原样回填；缺省为 `answer` |
| `sources` | array | 证据定位，每项 `{locator, quote, page?, type?}` |
| `uncertainty` | object | `{not_reported, conflicts, low_confidence}` 三数组 |
| `pending_human` | array | 需人工接管的条目 |
| `errors` / `degradations` / `limitations` | array | 异常、降级、限制说明 |
| `change_log` | array | `{step, action, status?, note?, digest?}` |
| `runtime` | object | `{engine, version, python, input_digest, file_count, files[]}` |

`output_contract` 的字段必须原样保留键名并出现在 result.json 顶层，缺值给 `null`/`[]`，未知字段不删除不改名。

## 状态语义

- `ok`：闭环完成，指标在容差内，证据齐全，无未决阻断。
- `partial`：完成部分环节，存在明确限制但已诚实标注（如缺 OCR、部分指标不可比）。
- `insufficient_evidence`：材料不足，无法完成主要判断；`not_reported` 列缺口。
- `input_error`：case.json 坏 JSON/坏编码/缺失等输入级错误；仍写合法骨架。

状态必须诚实：材料不足就写 `insufficient_evidence`，绝不编造数据或结论。

## 证据溯源规则

- 每个关键数值、结论、图元都要有 `sources` 项：`locator` + 逐字 `quote`。
- 冲突信息两项都记录，标 `source_conflict`；不静默择一。
- 不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 确定性规则

- 同一输入两次运行，result.json / report.md / materials.csv 字节一致。
- 禁止随机数与挂钟时间戳；文件与键遍历先排序；JSON 用 sort_keys。
- change_log 由最终状态确定性重算；`--merge` 列表整体替换，幂等。
- Agent 填充的数组按 locator 稳定排序；quote 用原文固定写法。

## 保留字段

`case_id`、`change_log`、`runtime` 由脚本维护，`--merge` 不覆盖（脚本自动忽略 patch 中的这三项）。

## 最小调用示例（示意输出，非正式案例）

输入 `/input/case.json`（示意）：

```json
{"case_id": "example-repro-001", "output_contract": {"answer": null}}
```

调用：

```bash
python3 -B scripts/main.py --input /input --output /app/output --work /app/work
# Agent 把分析结果写为 /app/work/patch.json 后幂等合并：
python3 -B scripts/main.py --input /input --output /app/output --work /app/work --merge /app/work/patch.json
```

`/app/work/patch.json`（示意，用于 `--merge`）：

```json
{
  "status": "ok",
  "answer": {
    "scope": "参数/代码/指标验算与差异归因（示例）",
    "stages": {
      "materials": {"found": ["paper_note.md"], "missing": []},
      "environment": {"python": "3.14", "seed": "42"},
      "parameters": [{"name": "lr", "value": 0.01, "source": "paper_explicit"}],
      "execution": [{"method": "method_a", "metric": 0.91, "ran": true}],
      "comparison": {"tolerance": "1e-3", "deviation": 0.004, "in_tolerance": false},
      "attribution": [{"cause": "implementation", "note": "示例"}],
      "conclusion": "partially_reproduced"
    }
  },
  "sources": [{"locator": "materials/paper_note.md#L2", "quote": "学习率 lr=0.01，seed=42。"}],
  "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": ["lr 单位未注明"]},
  "pending_human": []
}
```

示意输出 `result.json` 顶层结构（脚本实际生成，字段内容为示意）：

```text
{ "answer": {…}, "case_id": "…", "status": "ok", "sources": […],
  "uncertainty": {…}, "pending_human": [], "errors": [], "degradations": [],
  "limitations": [], "change_log": […], "runtime": {…} }
```

> 上述数值与字段内容均为示意，用于说明接口与完整调用流程，不冒充任何正式案例结果。
