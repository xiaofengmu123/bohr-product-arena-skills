# 文字修正与中英双语排版规则（bilingual-rules）

本 Skill 只做「文字」的修正与双语化，图形元素（形状、箭头、曲线、数据点、
误差棒、颜色、坐标、面板布局）一律保持不变。判定成功不看美观，只看三项可检验
标准：① 每个改动都能追溯到原文（locator + 逐字 quote）；② 术语规范、不逐字
直译、该保留的符号逐字保留；③ 布局与图面格式不变，只增/改文字。

## 1. 三种操作

| 操作 | 含义 | text_plan 写法 |
|---|---|---|
| correction | 修正错字、错译、术语、单位/正负号等 | 写 `corrected`，`original` 保留原文 |
| translation | 给出目标语言的地道翻译 | 写 `translated` |
| keep_as_is | 该文字必须逐字保留 | `keep_as_is: true`，`corrected`/`translated` 留空或同原文 |

## 2. 必须逐字保留（不得翻译、不得"纠错"）

- 基因/蛋白符号：TP53、BRCA1、AKT、p53、GAPDH 等；
- 物种拉丁双名：*Homo sapiens*、*Mus musculus*；
- 化学式与元素：H₂O、NaCl、CO₂、-NH₂；
- 单位与数值：10 μM、37 °C、5×10⁶ cells/mL、p < 0.05；
- 坐标刻度值、统计符号（SD/SEM/CI/n）、面板字母（A/B/C）、商标仪器名。

这些项在 evidence_map 中记 `claim_kind=keep_as_is`，quote 为原文。

## 3. 术语规范

- 用目标语言里该学科的标准术语，不做逐字直译：
  - signaling pathway → 信号通路（不写"信号路径"）；
  - Western blot → 蛋白质印迹/Western blot（按期刊惯例）；
  - transfection → 转染（不写"转导"）；transduction → 转导。
- 拿不准的术语写 `confidence=inferred` 并在 notes 说明依据；完全无把握的写
  `pending_human`，不硬翻、不编造。

## 4. 双语排版规范

- 默认中文在上、英文在下（`language_order: "zh_first"`）；英文字号约为中文的
  0.8 倍（`secondary_scale`），可设 `secondary_fill` 用浅灰区分层级。
- 双语是「同一点位上下两行」：原 label 位置不变，第二行用 tspan `dy` 下移
  1.25 倍行高，`x` 继承原元素，text-anchor 不变。
- 译文放不下时缩小该行字号，**不移动、不重排**其他元素；不改变画布尺寸。
- 只改 `<text>` 内容：不重建、不重绘数据，不新增/删除非文字元素。

## 5. text_plan.json（figure_spec）字段

```json
{
  "case_id": "…",
  "mode": "correct_only | zh2en | en2zh | bilingual",
  "language_order": "zh_first | en_first",
  "source_figure": "figure.svg",
  "source_figure_kind": "svg | overlay",
  "secondary_scale": 0.82,
  "secondary_fill": "#555555",
  "items": [
    {"id": "t1", "locator": {"svg_id": "label1"},
     "original": "逐字原文", "corrected": "修正后", "translated": "译文",
     "kind": "axis_label|legend_entry|annotation|title|tick|caption",
     "keep_as_is": false, "evidence_id": "ev1", "source_ref": "figure.svg",
     "confidence": "confirmed|inferred|pending_human", "notes": ""}
  ]
}
```

- 栅格底图（PNG/PDF 无文本层）用 `source_figure_kind: "overlay"`，`background`
  指向底图，items 的 `pos.{x,y}` 给文字锚点，`font_size/fill/anchor/font_family`
  指定双语文字样式。
- `locator` 是结构化定位（svg_id / page / anchor），`quote` 是逐字原文；二者
  缺一，validate 直接报错。

## 6. 常见错误（逐项规避）

1. 逐字直译而不是标准术语；
2. 翻译了基因/蛋白符号、单位、p 值；
3. 只改了部分 label，漏掉图例、轴标题、图注；
4. 为塞译文移动了形状或改了画布；
5. 中英文混在同一 label 里不按"上下两行"规则排版；
6. 把 OCR 不确定的原文当成确认事实（必须标 `basis="ocr"`，写入 uncertainty）。
