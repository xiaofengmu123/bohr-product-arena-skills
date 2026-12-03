# 文字修正与中英双语排版规范

本文件是 `plan.json` 填写与 `apply` 渲染的规范依据。改字与双语都要回到证据，不得脑补。

## 1. 先抽取，再假设

- 输入 SVG 用 `scripts/main.py extract` 抽取全部 `<text>`（含 tspan），生成
  `text_inventory.json` 与 `plan_template.json`；逐字读取，禁止凭文件名脑补。
- 输入是 PNG/JPG/PDF（无文本层）时标记 `ocr_needed`，用视觉识读/OCR 补文字，
  来源写 `basis:"ocr"` 并注明「需人工复核」。
- 坏 SVG：XML 解析失败时脚本用正则兜底抽取，Agent 仍需以视觉读图核对。

## 2. 修正规则（逐条可复核）

每条修正写 `correction.kind`，且必须给 `locator`（SVG 元素 id）+ `quote`（原文字逐字）：

| kind | 检查点 | 示例 |
|-|-|-|
| `typo` | 错别字、形近字 | 应为/应改字逐字写清 |
| `unit` | 单位符号、大小写、量纲 | `(C)`→`(°C)`、`um`→`μm` |
| `subscript` | 化学式/指数上下标 | `CO2`→`CO₂`、`10^3`→`10³` |
| `italic` | 基因斜体、蛋白/化合物正体 | 基因斜体；蛋白名、缩写正体 |
| `punctuation` | 中英标点、全半角 | 中文全角，英文半角；数值单位间空格 |
| `term` | 术语/译名一致性 | 同概念全图统一译名，首现给全称 |
| `gene_symbol` | 基因符号被翻译或改错 | TP53、AKT 两端不变 |
| `mojibake` | 乱码/编码损坏 | 记录损坏来源，修正值须有依据 |
| `none` | 无错，仅需双语 | 仍需给 quote 佐证「无错」 |

未发现错误时 `kind="none"`（显式负向核验，不静默）。不确定的改动写 `pending_human`，
不编造基因名/浓度/时间点/单位。

## 3. 双语排版规则

每个文字元素结构化字段：

```json
{
  "id": "t1", "match_by": "id", "original_text": "温度 (C)",
  "corrected_text": "温度 (°C)",
  "correction": {"kind": "unit", "note": "摄氏度符号"},
  "translation": {"lang": "en", "text": "Temperature (°C)", "mode": "line_below", "font_scale": 0.78},
  "protected": false, "evidence_id": "ev-001", "source_ref": "figure.svg", "status": "confirmed"
}
```

- 主语言保持原位置、原字号、原颜色；副语言用 `translation.mode` 决定排法：
  `line_below`（另起一行，字号 0.75–0.8 倍，浅灰 `#444`）、`line_above`、`inline`、`bracket`。
- **保护符号不译**：基因/蛋白符号（TP53、BRCA1、AKT）、化学式、缩写（PCR、IgG、DNA）
  在 zh/en 两端保持一致，不翻译、不改大小写。
- **数字与单位**：数字半角，数值 zh/en 两端一致；单位按期刊规范（`μmol/L` 不写 `umol/L`）。
- **术语**：用领域惯用名而非逐字直译（Western blot 不译作「西方印迹」）。
- 上下标用 `segments`（sub/sup/italic）或 Unicode 上下标（`CO₂`、`10³`），二选一，不混用。
- 不移动几何元素：只改 `<text>` 内容/新增 tspan，不改箭头、路径、坐标与配色。
- 溢出：副行过长先缩写（保留术语标准形），再考虑 inline/bracket；不缩主行到不可读。

## 4. 字体栈与缺字

默认字体栈：`Noto Sans CJK SC, Source Han Sans SC, WenQuanYi Micro Hei, Microsoft YaHei,
SimHei, PingFang SC, Arial, sans-serif`。缺 CJK 字体时记录替换或 `font_check="none"`，
并在 uncertainty 说明导出件可能缺字形。

## 5. 证据回写（data-* 属性）

`apply` 把每个文本元素回写：`data-evidence-id`、`data-source-ref`、`data-fix-kind`、
`data-status`、`data-original`。复核时用 `data-evidence-id` 反查 `evidence_map`，
比对 quote 与 claim，验证改字有据。

## 6. 确定性

无随机数；`apply` 仅依赖 plan 与源 SVG，同一 plan 两次运行输出一致。改一处文字只改
对应 `<text>`，不整张重画，保证几何与配色稳定。
