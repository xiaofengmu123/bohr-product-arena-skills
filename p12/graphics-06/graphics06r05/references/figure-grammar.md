# 电池性能图语法（figure-grammar）

本文规定「数据表 → figure_spec.json → SVG」的图型判定与图面语法，是 Agent 复核
自动推断结果、以及手工编辑 spec 后重绘的依据。所有规则都指向可检验的映射：
每条曲线、每个轴标签、每个图例项都要能追溯到数据表的某一列（locator + quote）。

## 1. 列角色（数据 → 图元映射）

解析器按表头关键词分配角色，命中顺序如下（先特指后泛指）：

| 角色 | 命中词（不区分大小写） | 图元用途 |
|---|---|---|
| cycle | Cycle / Cycle number / 圈数 / 循环次数 | x 轴（循环性能） |
| voltage | Voltage / Potential / E/V / 电压 / 电位 | y 轴（充放电曲线） |
| capacity_charge | Charge capacity / 充电容量 | 左 y 轴序列 |
| capacity_discharge | Discharge capacity / 放电容量 | 左 y 轴序列 |
| efficiency | Coulombic efficiency / CE / 库仑效率 | 右 y 轴序列（%） |
| capacity | Capacity / Specific capacity / 容量 / 比容量 | 兜底容量 |
| current / time | C-rate / Current / 时间 | 倍率或时间轴 |

未命中任何关键词时，回退为首两列数值作 x/y，并写入 `uncertainty` 提示人工复核。

## 2. 图型判定

| 判定条件 | 图型 | 轴与序列 |
|---|---|---|
| 有 voltage + capacity | charge_discharge | x=容量，y=电压；按 cycle 分组为多条曲线 |
| 有 cycle + (capacity 或 efficiency) | cycle_performance | x=圈数；左轴容量，右轴库仑效率（双轴） |
| 其他数值表 | xy | 首两列 |

数据文件多个时，每个文件产出独立子图 `fig{n}_{kind}.svg`；同文件含 cycle 列时
按圈数分组（默认取前 6 圈，可在 spec 中扩展）。

## 3. 轴与单位规则

- 单位必须来自数据表表头或 task.md 的逐字片段，**不得臆造**。表头含 `(mAh/g)`
  、`(V)`、`(%)` 时原样保留在轴标签。
- 库仑效率右轴默认 0–100 %（spec 中 `y_axes[1].min/max` 固定），除非材料另给范围。
- 电压轴、容量轴范围由数据自动外扩到 1/2/5×10^k 的 nice 刻度；spec 里显式
  `min/max` 优先于自动范围（改范围只改 spec，不重新解析数据）。

## 4. 图面语法（分层可编辑）

- 每个 `<polyline class="series">` 带 `data-source-ref`、`data-evidence-id`、
  `data-role` 属性，与 `evidence_map` 互指，可机器复核。
- 文本一律 `<text>`（可编辑、可检索），不栅格化文字；缺嵌入字体时如实标注。
- 配色用色盲友好调色板（10 色循环），线型 solid/dashed/dotted/dashdot 组合，
  保证灰度打印可区分。
- 图例与 series 同源：图例项 = series.name，改 name 即改图例，不另维护。

## 5. 期刊合规要点（复核时逐条对照）

- 线宽 ≥1.2 pt、字号 ≥11 px（按 300 dpi 约 8 pt），导出 PNG 宽 1600 px。
- 双轴图右轴刻度、右轴标题与左轴颜色/线型区分。
- 不出现材料中不存在的基因名、浓度、时间点或单位。
