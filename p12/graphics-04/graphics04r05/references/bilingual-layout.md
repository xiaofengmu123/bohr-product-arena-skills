# 文字修正与中英双语排版规范

适用：科研示意图中文字标签的纠错与中英双语版式重排。目标是把「文字理解」这步
留给 Agent，把「机械排版」交给脚本，保证同一份 plan 可重绘。

## 1. 先抽取，再假设

- 输入 SVG 用 `scripts/main.py extract` 抽取全部 `<text>`（含 tspan），生成
  `text_inventory.json` 与 `plan_template.json`；逐字读取，禁止凭文件名脑补。
- 输入是 PNG/JPG/PDF（无文本层）时，标记 `ocr_needed`，用视觉识读或 OCR 后人工
  补文字坐标；来源写 `basis: "ocr"` 并注明「需人工复核」。
- 位图输入可用 `new_svg_from_raster` 生成内嵌位图 + `text-overlay` 图层的 SVG 骨架，
  再逐条叠加修正后的文字。

## 2. 文字修正规则（逐条可复核）

每条修正写 `correction.kind`，且必须给 `locator`（SVG 元素 id）+ `quote`（原文字逐字）：

| kind | 检查点 | 示例 |
|---|---|---|
| typo | 错别字、形近字 | 应为/应改正字逐字写清 |
| unit | 单位符号、大小写、量纲 | `(C)` → `(°C)`、`um` → `μm`、`kg/L` → `kg L⁻¹` 视源规范 |
| subscript | 化学式/指数上下标 | `CO2` → `CO₂`（或 segments 下标）、`10^3` → `10³` |
| italic | 基因斜体、蛋白/化合物正体 | 基因名斜体；蛋白名、缩写正体；与全图一致 |
| punctuation | 中英标点、全半角 | 中文用全角标点，英文用半角；数值与单位间空格 |
| term | 术语/译名一致性 | 同一概念全图统一译名，首现给缩写全称 |
| spacing | 数字单位间距、中英文间距 | 数值与单位间半角空格，中文与英文间适当留白 |

未发现错误时 `correction.kind = "none"`（显式负向核验，不静默）。不确定的改动写
`pending_human`，不编造基因名/浓度/时间点/单位。

## 3. 双语排版规则

每个文字元素的结构化字段：

```json
{
  "id": "t1",
  "type": "title|axis_label|legend_item|tick_label|caption|annotation",
  "original_text": "温度 (C)",
  "corrected_text": "温度 (°C)",
  "correction": {"kind": "unit", "note": "摄氏度符号"},
  "translation": {"lang": "en", "text": "Temperature (°C)"},
  "bilingual_mode": "line_below|line_above|inline|bracket",
  "font_size_ratio": 0.78,
  "segments": null,
  "locale": "zh|en|mixed",
  "source_ref": "figure.svg",
  "evidence_id": "ev-001"
}
```

- 主语言保持原位置、原字号、原颜色；副语言用 `bilingual_mode` 决定排法。
- `line_below`/`line_above`：副语言另起一行，字号约为主行 0.75–0.8 倍，用较浅灰
  （如 `#444`）区分层级；`inline`/`bracket`：同一行内并列/括注，适用于短标签。
- 中文副行优先字体：`Noto Sans CJK SC, Source Han Sans SC, WenQuanYi Micro Hei,
  Microsoft YaHei`；缺字体在 uncertainty 记录并保持 `font-family` 回退链。
- 上下标用 `segments`（`style: sub|sup|italic`）渲染，或直接用 Unicode 上下标
  （`CO₂`、`10³`）；二者取其一，不要混用导致同一元素两处下标。
- 不移动几何元素：只改 `<text>` 内容/新增 tspan，不改箭头、路径、坐标与配色。
- 溢出处理：副行过长先缩写（保留术语标准形），再考虑 `inline`/`bracket`；不要缩主
  行字号到不可读，也不删科学信息。

## 4. 确定性保证

- `apply` 只做 plan → SVG 的确定性映射；同一 plan 两次运行产物一致。
- 图元 id 与 `content_map`/`evidence_map` 一一对应，SVG 元素带
  `data-evidence-id`/`data-source-ref`/`data-original`，可机器复核。
- 改一处文字只改对应 `<text>`，不整张重画，保证几何与配色稳定。
