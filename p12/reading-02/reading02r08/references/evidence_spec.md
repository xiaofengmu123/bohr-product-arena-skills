# evidence_map 规范（证据溯源强化）

本规范定义 result.json 中 `evidence_map` 的细粒度结构。核心原则：**每条结论
（claim）都必须能回到材料的逐字片段（locator + quote）**；数值、单位、轴类型、
系列归属、趋势判断概莫能外。无法回到逐字片段的结论不得标记为 `reported`。

## 1. 顶层结构

```json
{
  "schema": "1.1",
  "claims": [],
  "gaps": [],
  "conflicts": []
}
```

- `schema`：结构版本，当前固定 `"1.1"`。
- `claims`：结论列表，见 §2。
- `gaps`：材料中存在但像素/信息缺失、**不得构造**的缺口项（如“图注提到的图 3c，
  但未提供像素”）。每项含 `subject`、`reason`、`locator`。
- `conflicts`：同一指标多来源不一致时，两条都保留并标记 `source_conflict`。

## 2. claim 字段

| 字段 | 必需 | 说明 |
|---|---|---|
| `claim_id` | 是 | 本案例内唯一，如 `c01`、`c02` |
| `claim_type` | 是 | 见 §3 类型表 |
| `subject` | 是 | 结论对象（如 `x-axis scale`、`series:Control`） |
| `statement` | 是 | 一句可核验的断言，不用泛化文字 |
| `strength` | 是 | `direct_read`（图中直接可读）/ `inferred`（合理推断）/ `uncertain`（不确定） |
| `status` | 是 | `reported` / `not_reported` / `source_conflict` / `extraction_failed` |
| `evidence` | 是 | 证据列表，见 §4 |
| `value` | 否 | 结构化值，如 `{"kind":"linear"}`、`{"x":1.0,"y":2.3}` |
| `unit` | 否 | `{"symbol":"mV","magnitude":1e-3}`（由 `normalize_unit` 产生） |

`strength` 与 `status` 分离：`strength` 描述证据本身强度，`status` 描述该结论
最终是否成立。低置信的推断可写 `strength=inferred, status=reported`，但必须在
`uncertainty.low_confidence` 中登记理由。

## 3. claim_type 类型表

- `axis`：坐标轴类型（线性/对数/双轴）与范围
- `tick`：刻度起点、间隔、刻度值
- `unit`：单位及其量级（不把 mV 当 V）
- `series`：图例/系列及其与曲线的对应关系
- `datapoint`：单个数据点的坐标（像素 + 数据坐标）
- `trend`：趋势/统计结论（必须引图中证据）
- `errorbar`：误差线语义（SD/SE/CI/range，图注未说明则 `not_reported`）
- `significance`：显著性标记（如 `*`、`ns`、字母分组）
- `scalebar`：比例尺（长度 + 单位 + 换算）
- `panel`：子图编号与对应关系
- `caption`：图注原文与题注位置
- `calibration`：像素→数据坐标标定（scale / R² / max_residual）
- `curve`：数字化曲线（点到 data 坐标的换算）
- `chart_type`：图表类型（候选分类，需视觉确认）
- `table_cell` / `table_row` / `table_column`：表格元素
- `gap` / `not_reported` / `conflict`：缺口与冲突登记

## 4. evidence 字段（每条结论可有多条独立证据）

| 字段 | 必需 | 说明 |
|---|---|---|
| `locator` | 是 | 见 §5 locator 语法 |
| `quote` | 是 | 逐字引文：OCR 出的轴标签/图例文字、图注原文、表格单元格原文。不得改写 |
| `locator_type` | 是 | `pixel` / `panel_region` / `table_cell` / `caption` / `figure` / `series_pixel` |
| `bbox_norm` | 否 | 归一化包围盒 `[x0,y0,x1,y1]`（0–1） |
| `quote_source` | 是 | `ocr` / `pixel`（像素测量值）/ `caption` / `table` / `given` |
| `method` | 否 | 读取方法，如“轴标签 OCR + 刻度间距校验” |

一条结论可用多条证据交叉验证（例如轴标签 OCR 文本 + 刻度像素间距 + 图注陈述），
分别作为独立 evidence 条目写入同一 claim。

## 5. locator 语法

统一格式 `资源.区域.元素`，段用 `.` 分隔：

| 形式 | 含义 |
|---|---|
| `fig1.panelB.axis.x` | 图 1 子图 B 的 x 轴 |
| `fig1.panelB.axis.y.tick3` | 图 1 子图 B y 轴第 3 个刻度 |
| `fig1.panelB.series2.point7` | 图 1 子图 B 第 2 系列第 7 点 |
| `fig1.panelB.scalebar` | 子图 B 比例尺 |
| `fig1.panelB[0.12,0.23,0.85,0.87]` | 归一化包围盒定位的区域 |
| `tbl1.r5.c3` | 表 1 第 5 行第 3 列 |
| `tbl2.header.col4` | 表 2 表头第 4 列 |
| `fig3.caption` | 图 3 图注原文 |

像素级定位必须同时给出 `bbox_norm`；数据点另在 `value` 中保留像素坐标与标定后
的数据坐标，形成完整可复核的读取路径。

## 6. 校验规则（脚本自动执行）

`validate_evidence_map` 执行以下检查，任何一条失败即视为不合格：

1. `claims` 为列表且 `claim_id` 唯一。
2. `claim_type`、`strength`、`status` 必须在合法枚举内。
3. `status` 为 `reported` 或 `source_conflict` 的 claim，`evidence` 非空。
4. 每条 evidence 必须含非空 `locator`。
5. 每条 evidence 的 `quote` 必须是非空白字符串（逐字引文）。
6. `not_reported` / `gap` 结论必须出现在 `uncertainty.not_reported` 或
   `evidence_map.gaps` 中，不得静默省略。

## 7. 诚实降级边界

- 图注提到但**未提供像素**的其他子图：写入 `gaps`，注明“像素缺失，不可构造”，
  不得作为隐藏任务补齐。
- 误差线语义（SD/SE/CI）图注未说明：`status=not_reported`，不猜测。
- 单位不明或量级可疑：保留原文逐字引文，标 `low_confidence`，在 `pending_human`
  请求人工复核，不擅自换算。
- 标定残差大或 R² 低：`calibration` claim 标 `low_confidence`，注明需复核刻度。
- 图被裁剪、过曝、曲线重叠：记 `extraction_failed`，写清可人工接管位置。
- JPEG 无法标准库解码像素：像素类 claim 标 `extraction_failed` 或改用 OCR 证据。
