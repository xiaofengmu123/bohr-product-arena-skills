# 图形语法与降级规则（battery-performance-plotter）

本文件是 SKILL.md §3/§5/§7 的细则，供实现与复核使用。

## 1. 列角色识别（数据表 → 绘图语义）

按表头正则匹配（大小写不敏感），同一角色可有多列：

| 角色 | 匹配关键词 | 默认轴标签 |
|-|-|-|
| voltage | voltage / potential / V / 电压 / 电位 | Voltage (V) |
| capacity | capacity / cap / specific / 容量 / 比容量 | Specific capacity (mAh g⁻¹) 或 Capacity (mAh) |
| current | current / I / 电流 | Current (A) |
| cycle | cycle / 循环 / 圈数 | Cycle number |
| time | time / t / 时间 | Time (s 或 h) |
| efficiency | efficiency / coulombic / CE / 效率 | Coulombic efficiency (%) |

绘图语义判定优先级：

1. 有 `voltage` 且（有 `capacity` 或 `time`）→ **充放电曲线**：y=voltage，
   x=capacity（优先）或 time；若有 `cycle` 列则按循环分组，取 ≤8 条代表循环。
2. 否则有 `cycle` 且（有 `capacity` 或 `efficiency`）→ **循环性能图**：x=cycle，
   左轴=容量，右轴=库仑效率（CE）。容量列按表头 charge/discharge 区分充电/放电。
3. 均不满足 → `status=failed`，errors 写「无法推断绘图语义」。

## 2. 单位规则

1. 优先取表头括号/方括号原文：`Voltage (V)` → `V`；`Capacity (mAh/g)` → `mAh/g`。
2. 表头无单位时按量级推断，并标 `status=inferred`、写入 uncertainty：
   - voltage：绝对值 <1 → mV，否则 V；
   - capacity：表头含 specific/比容量或量级 20–1000 → mAh/g，否则 <10 → Ah，其余 → mAh；
   - current：<1 → mA，否则 A；time：>1000 → s，否则 h；efficiency → %。
3. 轴标签必须带单位：`Specific capacity (mAh g⁻¹)` 等，禁止裸数字。

## 3. 图面语法

- 布局：1600×1000 px；左轴为主轴，双轴时右轴用同色刻度+标签（CE 红 `#d62728`）。
- 刻度：nice-number 算法（步长取 1/2/2.5/5×10ᵏ），容量/循环轴下限强制为 0。
- 系列：充放电曲线用 polyline（线宽 2.2，无标记）；循环性能用 polyline+circle。
- 图例：右上角，色块与系列同源；文本为原生 SVG `<text>`，可编辑。
- 溯源：每个 polyline 带 `data-evidence-id` / `data-source-ref`，metadata 内嵌 provenance。

## 4. 导出预设与降级

- PNG：优先 `rsvg-convert` → `inkscape` → `magick`/`convert` → `cairosvg`(subprocess) →
  标准库光栅回退（轴框+网格+曲线/散点，文字省略，`note` 说明）。
- PDF：`rsvg-convert -f pdf` → `inkscape` → `cairosvg`，全失败记 `status=failed`。
- 导出记录必含 `path/format/status/note`；PNG 额外含 `width_px/height_px/color_space`。

## 5. result.json 字段约定

- `case_id`：优先 `case.json` 的 case_id → id → challenge_id → `unknown`。
- `status`：`complete`（主产物齐全且导出成功）/`partial`（部分导出失败或仅 SVG）/
  `failed`（无法绘图）/`insufficient_evidence`（无数据）。
- `primary_outputs`：至少含 `figure.svg`；PNG 成功时追加 `figure.png`。
- 空数组必须有说明：无 pending_human 可保持 `[]`，但 sources/uncertainty 空时须在
  uncertainty 注明原因。
