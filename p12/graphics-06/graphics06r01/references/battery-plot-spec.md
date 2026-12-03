# 电池充放电与循环性能作图规范（battery-plot-spec）

本文件是渲染器与 Agent 共用的领域规则源。图表内容只能来自实际输入数据，
不允许凭文件名或领域印象脑补化学式、容量、电压、循环数或单位。

## 1. 支持的图型与判定

| 图型 | 数据形状 | 轴约定 | 判定依据 |
|-|-|-|-|
| 充放电曲线 charge_discharge | 同一 cycle 多行，含电压+容量 | x=容量，y=电压 | 存在 voltage 列且 (无 cycle 列或每圈样本数 > 1.5) |
| 循环性能 cycle_performance | 每圈一行，含 cycle+容量(±CE) | x=循环圈数，左 y=容量，右 y=库伦效率 | 存在 cycle 列且每圈约一行 |
| 双面板 dual | 两类文件同时存在 | 左=充放电曲线，右=循环性能 | 上述两者同时成立 |

两图并存时按论文惯例双面板并排：左充放电曲线、右循环性能。

## 2. 列名识别（canonical roles）

识别大小写/下划线/括号单位变体，命中后落到统一角色：

- `cycle`：cycle / cycle number / cyc # / 循环 / 圈数
- `charge_capacity`：charge capacity / chg cap / 充电(比)容量
- `discharge_capacity`：discharge capacity / dchg cap / dis cap / 放电(比)容量
- `specific_capacity`：specific capacity / mAh/g / 比容量（优先于裸 capacity）
- `capacity`：capacity / cap / 容量（无 charge/discharge 前缀时）
- `voltage`：voltage / potential / 电压 / 电位
- `ce`：coulombic efficiency / efficiency / CE / 库伦(仑)效率
- `step`：step / mode / type / state / 步骤 / 工步

单位优先取列名括号内值（如 `Voltage (V)` → V），否则按角色默认值：
`specific_capacity→mAh/g`、`voltage→V`、`ce→%`、`capacity→mAh`。

## 3. 画法约定（保证系列图一致、图例与数据同源）

- 充放电曲线：**同圈同色**，充电实线、放电虚线（`6,4`）；图例标签
  `1st chg / 1st dchg / 50th chg / 50th dchg …`。
- step/mode 列缺失时，按「电压随容量先升后降」切分充/放段，并在
  `evidence_map.notes` 标 `phase=inferred`，`status=inferred`。
- 循环性能：放电容量（左轴，方块标记）、充电容量（左轴，圆点）、
  库伦效率（右轴，三角标记，虚线 `6,4`，绿色 `#2ca02c`）。
- 容量角色优先级：`discharge_capacity > charge_capacity > capacity >
  specific_capacity`；同图只画最优先的一个容量系列，避免重复。

## 4. 证据溯源规范（本包强化点）

每个关键结论/数据序列/关键数值都必须指回材料的逐字片段：

- `evidence_map` 每条含 **`locator`（结构化对象）**：`kind`（`csv_column`/
  `csv_range`/`file`/`table_shape`）、`file`、`header_row`、`data_rows`、
  `column`、`column_index`；不再用自由文本 page/anchor。
- `quote` 必须为**逐字原文**：表头行全文，或抽样数据行全文
  （写入 `sample_rows`，含原始行号与解析后键值）。
- `status` 五态：`confirmed`（quote 支持）、`inferred`（合理推断，notes 写
  推理）、`pending_human`（需人工）、`conflict`（两来源不一致都记录）、
  `not_reported`（材料未记载，用于显式负向核验）。
- `unit` 与 `transform`（`raw`/`derived`/`computed`）随 series 证据记录；
  关键数值（首圈容量、末圈容量、容量保持率）单独建立证据条目。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG `data-evidence-id`/
  `data-source-ref`，图元可机器复核；SVG 内嵌 `metadata#plot-geometry`
  几何 JSON，使 SVG 自带可重绘信息。

## 5. 导出与期刊参数

- 主产物：可编辑分层 SVG（可改标签不整张重画）。
- PNG：优先外部渲染器（rsvg-convert/inkscape/magick），无则用内置
  光栅化（纯标准库，与 SVG 同源），`tool=stdlib-rasterizer`，如实标注。
- PDF：仅当存在 SVG→PDF 渲染器时产出，否则 `status=failed+reason`，
  不伪造 PDF。
- 画布 1600×1000 px，`dpi=300`，`color_space=RGB`，`font_check=rasterized`。
