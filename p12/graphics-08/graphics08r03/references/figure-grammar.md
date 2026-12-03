# figure-grammar.md — 计数与误差线图的图形语法

本文件定义 `figure_spec.json` 的字段语义、SVG 图层结构与必须遵守的科学规则。
渲染器只做确定性几何计算，语义正确性由 agent 在抽取阶段负责。

## 1. figure_spec.json 字段

```json
{
  "version": "1",
  "figure": {
    "type": "bar_with_errorbar | dot_with_errorbar | bar | dot",
    "width": 900, "height": 560,
    "title": "", "x_label": "", "y_label": "Count", "unit": "",
    "error_bar_type": "SD | SEM | 95CI | (空)",
    "error_bar_caption": "Bars show mean ± SD; dots are individual plates; n = independent experiments.",
    "show_points": true, "baseline_zero": true,
    "series": [
      {"id": "s1", "label": "Control", "value": 12.0, "error": 1.5,
       "n": 3, "points": [10.0, 12.0, 14.0],
       "evidence_id": "ev_001", "source_ref": "paper.pdf"}
    ]
  }
}
```

- `value`：计数或均值（图上主高度）。
- `error`：误差线的**半宽**（SD、SEM 或 95%CI 的半宽，单位与 value 一致）。
- `error_bar_type`：必须与来源一致；SD 与 SEM 不可混用。来源未说明时置空，
  并在 uncertainty 写 `not_reported`，图例显示 `Error bar: unspecified`。
- `n`：独立实验样本量（不是技术重复数）。来源未给独立 n 时置 null，标 n=unknown。
- `points`：个体数据点。n≤30 时建议给出全部点；缺省时渲染器用 `value` 单点占位。
- `baseline_zero`：计数类柱状图必须为 true（柱从零开始，面积与数值成比例）。

## 2. SVG 图层结构

生成文件为分层可编辑 SVG，机器可复核：

```text
<g id="axes">   坐标轴、刻度、网格、标题、轴标签
<g id="legend"> 误差线类型、数据点含义、单位
<g id="series"> 柱 / 误差线 / 数据点 / n 标注 / 分组标签
<g id="caption"> 图注（最多两行）
```

- 每个 series 图元携带 `data-evidence-id`，指回 evidence_map 条目。
- 文本全部为可编辑 `<text>`，字体族 `Arial, Helvetica, sans-serif`。
- 配色为色盲友好固定调色板（PALETTE 顺序取色，无随机）。
- 渲染无随机数、无时间戳，同输入字节一致。

## 3. 科学规则（必须逐条核对）

1. **计数类数据用柱状图时基线必须从 0 开始**，禁止截断纵轴；对数轴不画柱。
2. **误差线类型必须明确**：SD 描述样本离散，SEM=SD/√n 描述均值精度，95%CI 描述
   推断不确定性；三者不可互换，图注必须写明是哪种。
3. **n 必须标注**：图面每柱/每点上标 `n=`，图注说明 n 是独立实验还是技术重复。
4. **小 n（如 n≤10）必须显示个体数据点**，避免柱状图掩盖分布。
5. 误差不能小于 0；下误差线低于 0 时渲染器截断到 0（计数不可能为负）。
6. 组间比较的显著性标记（*/P 值）不能替代误差线定义；如需标记，单独写 evidence。

## 4. 数值与单位

- 数值格式用 `%.4g`（整数不带小数点），由渲染器统一格式化，保证确定性。
- 单位（如 CFU、cells/well、colonies/plate）来自材料，图面 y 轴标签或图注写明；
  材料未给单位时置空并在 uncertainty 记 `not_reported`。
- Y 轴刻度用 1/2/2.5/5×10^k 的「漂亮刻度」，上限取 (max(value+error))×1.14 再取整。
