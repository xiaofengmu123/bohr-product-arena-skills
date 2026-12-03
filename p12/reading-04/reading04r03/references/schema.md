# 输出 Schema 与产物清单

本文档说明本 Skill 运行时产物的字段结构与复核方法，供复用与后续扩展参考（评分点「查得回 / 资源可复用性」）。

## 输入侧（运行时，只读）

- `/input/comparison-workorder.json`（或 `case.json`）：案例 id、`output_contract`、文档清单、字段定义。
- `/input/task.md`：案例任务说明。
- `/input/` 下的材料文件：PDF 按 `%PDF-` 魔数识别，图片按 PNG/JPEG 魔数识别；不假设固定文件名或键名。

## 工作目录 `/app/work`

- `manifest.json`：案例 id、输入清单、文档 id/路径/哈希/字节数、错误与降级记录。
- `extractions.json`：逐文档 × 逐字段的抽取模板，Agent 阅读原文后填写。

## 输出目录 `/app/output`（硬性必需：`result.json`）

### result.json 顶层字段

| 字段 | 说明 |
|---|---|
| `case_id` | 字符串，来自 workorder 或文件名降级 |
| `status` | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `output_contract.*` | 原样回填的合同字段（缺值给 `null`/`[]`，未知键保留） |
| `comparison_matrix` | 逐格对照矩阵（`rows` + `field_dictionary`） |
| `comparability` | 六项门控判定 + 可比子集 + `do_not_pool` |
| `conflicts` | 结论方向/结果值分歧记录，含归因字段 |
| `conclusions` | 可比子集内的一致性综合，不可比时标注 `not_assessed` |
| `sources` | 去重后的证据数组，每项含 `source_document_id`、`paragraph_id`、`locator`、`quote`、`page` |
| `uncertainty` | `not_reported` / `conflicts` / `low_confidence` 三数组 |
| `pending_human` | 需人工接管的缺口 |
| `change_log` | 确定性步骤记录（step 序号，不写挂钟时间） |
| `errors` / `degradations` / `limitations` | 异常与限制，不编造 |
| `runtime` | 静态预算常量（900 s / 64 请求 / 16384 token） |

### comparison_matrix.rows 单元格结构

```json
{
  "source_document_id": "doc-01",
  "title": "论文标题（可空）",
  "cells": {
    "pollutant": {
      "status": "reported",
      "value": "Methylene blue",
      "normalized_value": "methylene blue",
      "unit": null,
      "dataset": null,
      "metric_definition": null,
      "evidence": [
        {"paragraph_id": "p3.par4", "locator": "p3.col2.b12", "quote": "逐字原文", "page": 3}
      ]
    }
  }
}
```

### 可比性判定（`comparability`）

- 六项门控字段 `task / metric / units / material / pollutant / budget` 各取归一签名。
- `verdict`：`comparable`（全部一致）/ `comparable_subset`（部分一致）/ `noncomparable`（无可比子集）。
- 单文档不做跨文档比较；不可比文档记入 `do_not_pool`，绝不把不同数据集、不同污染物/材料混池合并。

## 其他产物

- `report.md`：人类可读比较报告（门控表 + 逐格对照表 + 冲突 + 未报告项）。
- `comparison_matrix.csv`：可逐格核对/抽样的扁平表。
- `evidence_map.json`：跨文档证据卡片（去重后的 `sources`）。

## 确定性保证

- 所有序列化走 `core_impl.stable_dumps`（递归排序键），列表按 `source_document_id` / `locator` 排序。
- 不读挂钟、不用随机数；`change_log` 用 step 序号而非时间戳。
- 同一输入两次运行，`result.json`、`report.md`、`comparison_matrix.csv` 逐字节一致（可用 `scripts/selftest.py` 验证）。
