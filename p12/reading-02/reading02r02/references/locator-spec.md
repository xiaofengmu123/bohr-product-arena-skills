# 证据定位规范（locator + quote）

## 1. 目的

`result.json` 的 `sources` 与 `figures[].evidence` / `tables[].evidence` 必须让任何复核者
（人或 Agent）能不依赖作者上下文，回到原图/原表的**具体位置**并核对读数。定位分两半：

- `locator`：结构化位置，语法固定、可机器解析；
- `quote`：该位置上的**逐字**文本（OCR/视觉读出），或无文字处的**读数依据**字符串。

两者缺一不可。`quote` 不得改写、意译、补字；读不出就写 `quote:""` 并把该点标
`extraction_failed`，而不是编一个。

## 2. locator 语法

```text
fig<idx>[.<subplot>].<element>[.<detail>]
fig<idx>[.<subplot>].region[x0,y0,x1,y1]
tab<idx>.r<row>c<col> | tab<idx>.header.<colname> | tab<idx>.note.<n>
doc.p<page>[.col<col>.b<block>]
```

- `idx`：从 1 起的图/表序号（按案例材料出现顺序或 task.md 指明）。
- `subplot`：子图编号，用题注原文（如 `A`/`a`/`i`/`left`），缺省省略。
- `region[x0,y0,x1,y1]`：**整数图像像素**，原点在左上角，x 向右、y 向下；
  指覆盖该元素的包围盒，用于“没有文字可引用”的曲线段/数据点/误差线/比例尺。
- `doc.p<page>`：PDF/文本材料的页码定位。

## 3. 元素名（element）

| element | 含义 | 示例 |
|---|---|---|
| `xaxis` / `yaxis` | 底/左坐标轴（含刻度、标签、单位） | `fig1.A.yaxis` |
| `yaxis2` / `xaxis2` | 右/顶坐标轴（双轴图） | `fig1.yaxis2` |
| `legend` | 图例 | `fig1.legend` |
| `series.<name>` | 某条曲线/系列，`name` 用图例原文 | `fig1.series.Control` |
| `datapoint.<i>` | 第 i 个数据点（按系列内顺序） | `fig1.series.A.datapoint.3` |
| `errorbar.<i>` | 第 i 个误差线 | `fig1.series.B.errorbar.2` |
| `peak.<i>` | 第 i 个峰 | `fig2.peak.1` |
| `sig.<i>` | 第 i 个显著性标记 | `fig1.sig.2` |
| `scalebar` | 比例尺 | `fig3.scalebar` |
| `panel_label` | 子图编号标签（A/B/C…） | `fig1.A.panel_label` |
| `caption` | 图题/图注 | `fig1.caption` |

## 4. quote 规则

- 文字类元素（轴标签、图例、刻度数字、显著性标记、表单元格、图注）：`quote` = 该元素
  上 OCR/视觉读出的**逐字原文**，含原始大小写、上下标记法（如 `10^-2`）、单位写法。
- 无文字元素（数据点、误差线、曲线段、比例尺线段）：`quote` = 读数依据，至少包含
  标定公式与两端刻度，例如：
  `x ticks: 120px->0, 380px->100, linear; pt px=250`。
- 对扫描件/无文字层的 OCR 结果，`sources[]` 项须加 `"type":"ocr"` 或 `"source":"ocr"`。
- 冲突值（两个来源不一致）两条都记录，`uncertainty.conflicts` 中标 `source_conflict`，
  并在对应 evidence 项加 `"conflict": true`。

## 5. 示例

```json
{
  "locator": "fig1.A.xaxis",
  "quote": "Time (min)",
  "type": "axis_label",
  "page": null
}
{
  "locator": "fig1.A.series.Control.datapoint.3",
  "quote": "x ticks: 120px->0, 380px->100, linear; px=250",
  "type": "datapoint"
}
{
  "locator": "tab1.r4c2",
  "quote": "12.4 \u00b1 0.3",
  "type": "cell"
}
```

## 6. 禁用写法

- 只用文件路径不用元素/区块定位（如仅 `figures/fig1.png`）——太粗。
- `quote` 写“见图 1”或“如左图所示”——不是逐字证据。
- 定位与 quote 不匹配（locator 指 x 轴、quote 是 y 轴标签）。
- 对读不出的元素给一个凭空猜的 quote。
