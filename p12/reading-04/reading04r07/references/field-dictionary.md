# 字段字典（统一字段定义）

本文档是"对得齐"的契约：所有文献的抽取必须使用下表规范字段名，取值口径一致，逐格对照才有意义。字段名与 `scripts/compare.py` 的 `CANONICAL_FIELDS` 一一对应，勿自造同义词（如"催化剂"应写 `material`、"降解率"应写 `metric`）。

## 1. 字段总表

| 规范名 | 含义 | 取值形式 | 是否可比性轴 | 证据要求 |
|---|---|---|---|---|
| `task` | 研究任务/问题 | 一句话：对象+目标 | 是 | 引原文问题句 |
| `object` | 研究对象/系统 | 材料-污染物体系等 | 否（结果字段） | 引原文对象句 |
| `material` | 材料/催化剂/样品 | 化学名或商品名 | 是 | 引原文材料句 |
| `pollutant` | 污染物/底物/染料 | 化学名 | 是 | 引原文底物句 |
| `data_source` | 数据来源/数据集 | 数据集名、版本、来源 | 否（结果字段） | 引原文数据句 |
| `method` | 方法/模型/设置 | 方法名+关键超参 | 否（结果字段） | 引原文方法句 |
| `conditions` | 实验条件 | 温度、时间、光照等 | 否（结果字段） | 引原文条件句 |
| `budget` | 样本量/预算/规模 | n=、批次数、时间尺度 | 是 | 引原文样本句 |
| `metric` | 评价指标名称 | 降解率/速率常数等 | 是 | 引原文指标句 |
| `metric_value` | 指标数值 | 数字 | 否 | 引原文数值句 |
| `units` | 指标单位 | %、mg/L、min⁻¹ 等 | 是 | 随数值记录 |
| `conclusion` | 主要结论 | 结论句+方向 | 否（结果字段） | 引原文结论句 |
| `limitation` | 局限性 | 一句限制 | 否（结果字段） | 引原文局限句 |

七个结果字段（object/data_source/method/conditions/metric/conclusion/limitation）对应评分维度要求的"字段组"；六个可比性轴（task/metric/units/material/pollutant/budget）对应组织方 v2 输入接口要求的可比性判据。

## 2. extracts.jsonl 行格式

`scripts/compare.py` 读取 `/app/work/extracts.jsonl`，每行一个 JSON 对象：

```json
{
  "source_document_id": "doc-01",
  "paragraph_id": "p3.col2.b12",
  "page": 3,
  "field": "pollutant",
  "value": "methylene blue",
  "unit": null,
  "quote": "degradation of methylene blue was studied",
  "status": "reported",
  "direction": null,
  "source": "pdf-text",
  "notes": ""
}
```

字段约定：

- `source_document_id`：必须与 `/app/work/manifest.json` 分配的 `doc-NN` 一致（bootstrap.py 按路径排序确定性分配）。
- `paragraph_id`：回到原文的定位，推荐 `p<页>.col<栏>.b<块>`；至少保留页号，`page` 单独给整数。
- `field`：只允许上表规范名；未知字段保留但不会进入矩阵行。
- `status`：`reported`（有取值）/ `not_reported`（原文没有）/ `conflict`（同文档同字段多值矛盾）/ `extraction_failed`（可读但无法抽取）；低置信用 `low_confidence`。
- `direction`：仅 `conclusion` 需要，取 `positive` / `negative` / `neutral` / `mixed` / `unstated`。
- `quote`：逐字原文，不得改写、不得概括；这是"查得回"的硬证据。
- `source`：`pdf-text` 或 `ocr`，扫描件用 OCR 时必须标 `ocr`。

## 3. 单位归一规则

`compare.py` 对 `units` 做保守归一：小写、去空格、统一上标与乘号，映射 `L⁻¹`→`/L`、`μ`→`u`。仅两组合并是数值无损的等价换算，其余不同单位一律判 `noncomparable`，不臆造摩尔质量换算：

- `g/L` = `mg/mL`（数值相等）
- `mg/L` = `μg/mL`（数值相等）

涉及摩尔浓度（mol/L ↔ mg/L）、百分比与质量浓度互转时，需要物质摩尔质量或密度，脚本不猜测，判为不可比并在 `comparability.units.detail` 保留双方原值，交人工判定。

## 4. 六轴可比性判据

| 轴 | comparable | noncomparable | unreported |
|---|---|---|---|
| task | 各文档任务同向同对象 | 任务对象/目标不同 | 未报告 |
| metric | 指标名称相同 | 指标名称不同（如降解率 vs 速率常数） | 未报告 |
| units | 单位归一后相同或属无损等价组 | 单位不同且需物质参数才可换算 | 未报告 |
| material | 同一材料/催化剂 | 不同材料 | 未报告 |
| pollutant | 同一污染物/染料 | 不同染料/底物 | 未报告 |
| budget | 样本量/预算同量级 | 规模明显不同（如 n=3 vs n=1000） | 未报告 |

`compare.py` 输出 `comparability.<axis>.status` 与 `.reason`；任一轴为 noncomparable 或 conflict 时 `conclusions.synthesis_allowed=false`，禁止跨文献数值合并（不同数据集、不同染料不得池化）。
