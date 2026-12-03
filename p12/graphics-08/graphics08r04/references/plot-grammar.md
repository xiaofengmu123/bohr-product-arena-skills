# 图面语法与数据规范（plot-grammar）

本文件定义 `figure_spec.json` 的结构、误差棒语义、列识别与证据状态，供渲染器与人工复核共用。

## 1. figure_spec.json 结构

```json
{
  "schema": "sci-bio-bar-error/1",
  "kind": "bar_error",
  "title": "标题（来自 task.md 首行，去除 #）",
  "x_label": "分组轴标题",
  "y_label": "数值轴标题（取数据表 value 列名）",
  "y_unit": "",
  "error_bar": {"type": "sem|sd|ci|not_reported", "ci_level": 0.95},
  "size": {"width": 1600, "height": 1000},
  "series": [
    {"name": "系列名", "groups": [
      {"label": "组名", "series": "", "value": 12.3,
       "error": 1.2, "error_low": null, "error_high": null,
       "n": 5, "evidence_id": "ev_001", "color": null, "notes": ""}
    ]}
  ]
}
```

- 单系列时 `series` 只含一个元素；多个系列（检测到第二个非数值列）自动分组柱。
- `error_low/error_high` 用于非对称误差（如 CI 上下界）；为 null 时取对称 `error`。
- 柱体、误差线与证据通过 `data-evidence-id` 互指，机器可复核。

## 2. 误差棒语义（决定图例与解释）

| type | 含义 | 来源判定 |
|-|-|-|
| `sd` | 标准差 SD | 表头含 sd/stdev/std/deviation |
| `sem` | 标准误 SEM = SD/√n | 表头含 sem/se；或原始数据默认（记 inferred） |
| `ci` | 置信区间，默认双侧 95% | 表头含 ci/confidence |
| `not_reported` | 未注明 | 表头仅 error/err；不臆造语义，图注「not stated」 |

原始重复测量值确定性计算：`n=len(x)`，`mean=Σx/n`，`SD=样本标准差`，
`SEM=SD/√n`，`95%CI = t_{(0.975, n-1)} × SEM`。t 分位数由正则化不完全 beta
函数（Numerical Recipes 连分式）纯标准库实现；n-1≥1000 时用正态近似 z=Φ⁻¹(0.975)。

## 3. 列识别（启发式，可被 agent 覆盖）

- `LABEL_RE`：group/treatment/condition/sample/genotype/dose/… 或首个非数值占优列。
- `N_RE`：`n`/sample size/replicate/count/例数/样本数/重复/数量。
- `ERROR_RE`：sd/sem/se/ci/error/err/stdev/std/误差/误/lower/upper。
- `MEAN_RE`：mean/avg/value/fold/expression/浓度/表达/均值/平均。
- 摘要表：有 error 或 n 列 + value 列 → 直接成柱。
- 原始数据：label + 单个数值列（长格式，按组汇总）或 label + 多个数值列（宽表复制品）。

`count` 列语义有歧义（可能是样本量 n，也可能是被计数的值）；若既无 mean 列又无其他
数值列，自动把 count 当作被计数值并在 uncertainty 注明。agent 可编辑 spec 覆盖。

## 4. 渲染分层（SVG）

- `layer-grid`（浅灰网格）、`layer-axes`（轴框/刻度/刻度标签）
- `layer-bars`（rect，id=`bar-<series>-<group>`）
- `layer-errorbars`（竖线 + 上下帽，id=`err-<series>-<group>`）
- `layer-annotations`（值标签 + `n=<整数>` 标签）
- `layer-xlabels`（组标签，>4 组且名长时自动 -30° 旋转）
- `layer-legend`（误差棒语义 + n 说明 + 系列色块）
- `layer-title`（标题、y 轴含单位、x 轴标题）

坐标确定：y 轴从 0（或负值最小值）起，`nice_ticks` 生成 6 级「好看」刻度；柱宽单系列
取槽位 55%（上限 120px），多系列按系列数均分。字号/颜色/边距全部写死，保证重复运行
结果一致。

## 5. 证据状态与引用

- 每条 `evidence_map` 必须含 `locator`（file/row/column 或 anchor）与 `quote`（逐字原文，
  摘要表取该行原样拼接，原始数据取该行原值）。
- 六态：`confirmed / computed / inferred / not_reported / conflict / pending_human`。
- `basis`：`text`（原文）或 `computed`（由原文值确定性计算）。
- 冲突不隐藏：同一指标两来源不一致时两条都记录并标 `conflict`。
