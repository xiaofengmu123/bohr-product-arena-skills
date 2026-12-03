# 电池充放电与循环性能绘图规范

本规范是 `scripts/core.py` 列角色归一化与 `scripts/main.py generate` 生成
`figure_spec.json` / `plot_data.json` 的依据，也是评审复核「数据→曲线映射是否
正确」的对照表。改数据后重跑 `generate` 即可按本规范重绘。

## 1. 三类标准图

| 图型 | 横轴 | 左纵轴 | 右纵轴 | 数据来源文件角色 |
|-|-|-|-|-|
| 充放电曲线 (charge-discharge) | 比容量 mAh/g（或 mAh/Ah） | 电压 V（或 mV） | 无 | detail（含 voltage + capacity + direction/cycle） |
| 循环性能 (cycling) | 循环次数 | 比容量 mAh/g | 库仑效率 % | summary（含 cycle + 充/放容量，可选 CE） |
| 倍率性能 (rate，可选) | 循环次数 | 比容量 | 库仑效率 % | summary（含 rate 列） |

判据：同时有 voltage 与 capacity/direction 列 → detail；有 cycle 与
充/放容量或 CE 列 → summary。两者都存在时各自成图。

## 2. 必须遵守的映射规则

- 充/放不颠倒：`direction` 为 charge/充电/1 → 充电曲线；discharge/放电/0 → 放电
  曲线。方向无法识别时，曲线标签只写循环号，不臆断方向。
- 电压窗口：以数据实测范围为轴限，不擅自截断，也不补数据点。
- 容量单位：只采用表头可确认的单位（mAh/g、mAh、Ah、Ah/g）；表头未写单位时
  `x_unit`/`y_unit` 留空并在 `uncertainty` 记录，不编造。
- 库仑效率必须用右轴（twinx），与容量左轴区分；CE 单位固定 %。
- 循环号必须为整数且按升序；数据乱序时按 cycle 排序后绘图。
- 选中展示的循环数 ≤ 6：默认取第 1、第 2、若干中段与末次循环。

## 3. 列角色归一化表（中英文同义）

| 角色 | 常见表头 |
|-|-|
| cycle | cycle, cycle number, 循环, 循环次数, 周数 |
| charge_capacity | charge capacity, 充电比容量, 充电容量, chg cap |
| discharge_capacity | discharge capacity, 放电比容量, 放电容量, dis cap |
| coulombic_efficiency | coulombic efficiency, CE, 库仑效率, 库伦效率, 效率 |
| voltage | voltage, V, 电压, potential |
| capacity | capacity, 比容量, specific capacity, 容量 |
| direction | state, direction, charge/discharge, 充放电, step, mode |
| time | time, 时间, t(h), test time |
| current | current, I, 电流, current density |
| rate | C-rate, C rate, 倍率, rate |

归一化时先去掉表头括号内单位，再按精确匹配→包含匹配两级判定；命中顺序为
charge_capacity 优先于通用 capacity，避免把「charge capacity」误判为通配容量。

## 4. 版式与可复现性预设

- 分辨率 300 dpi；默认图幅 6.0 × 4.5 in；字体 DejaVu Sans（无中文字体需求时）。
- 颜色固定调色板：`#1f77b4 #d62728 #2ca02c #ff7f0e #9467bd #17becf …`，同一
  图内同系列颜色稳定。
- 网格：虚线、线宽 0.5、透明度 0.6；图例 frameon=False、字号 8。
- 输出三种格式：PNG（300 dpi）、SVG（可编辑矢量）、PDF（可嵌入论文）。
- 所有可绘图序列先落入 `plot_data.json`，绘图脚本只读取该 JSON，保证
  「改数据→重跑 generate→重跑 render」结果一致。

## 5. 异常与降级约定

- 表头无法归一化 → 文件标 `unparseable`，写入 `uncertainty`，不参与绘图，不猜测。
- 无 matplotlib → 回退纯标准库 SVG 渲染器（产出可打开矢量图），并在
  `degradations` 注明「未用 matplotlib，排版简化」。
- 数据为空/单点 → 不产出该图，`uncertainty` 记录原因，`status` 不冒充 complete。
- 任一导出失败 → 保留 SVG 源文件与 `plot_figures.py`，`errors` 记录失败项。
