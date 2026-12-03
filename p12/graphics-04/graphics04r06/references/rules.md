# 文字修正与中英双语排版规则 / 降级策略

## 1. 修正类（文字修正）

只改文本层，不动图形、坐标、连线、配色、箭头。逐处锁定，原字与目标字都要
原样引用：

- 错别字：`Endoplasmic Reticlum` → `Endoplasmic Reticulum`；`celular membrane`
  → `cell membrane`；`Recetor` → `Receptor`。
- 基因/蛋白符号格式规范化：`PDL1` → `PD-L1`；大写斜体规则按领域惯例，不确定
  就标 `inferred` 或 `pending_human`，不臆造。
- 一处只改一处；改前确认 `old_text` 与图上逐字一致，否则先修正 inventory。

## 2. 翻译与双语排版

- 三个方向：中→英、英→中、双语对照（原文 + 译文）。双语默认「原文在上、译文
  在下」，译文字号约为原文 0.8–0.9 倍、颜色略淡（#555），不遮挡数据。
- 术语用学科标准译名，不逐字直译：`Fold Change`=差异倍数、`Alignment`=比对、
  `Read Depth`=测序深度、`Signaling pathway`=信号通路。
- 保持不变的清单（protected）：基因/蛋白符号（TP53、AKT、EGFR、BRCA1）、缩写
  （PCR、IgG、MAPK、Western blot）、拉丁学名、化学式、单位、数值、统计量、
  面板字母（A/B/C）。
- 中英混排字体：中文宋体/黑体 + 英文/数字 Times New Roman 或 Arial；SVG 里
  用 `font-family` 回退链（如 `Arial, "Times New Roman", "SimSun", sans-serif`），
  目标环境缺中文字体时优先英文在前、中文放 evidence_map，避免渲染成方框。

## 3. 图面复核（机器 + 读图）

- 程序级：文字是否溢出卡片、译文是否截断、y 坐标是否重叠、`&`/`<`/`>` 是否
  正确转义（SVG 源码中 `&amp;`/`&lt;`/`&gt;`）。
- 读图级：Agent 导出 PNG 后用读图工具逐张核对——是否缺字/方框/乱码、双语是否
  对齐、是否误改未授权文字、图例与正文是否仍一致。

## 4. 降级与诚实标注

| 场景 | 处置 |
|-|-|
| 缺 SVG，只有位图 | `basis=ocr`，sources 标「OCR 识别，需人工复核」，不确定的字不写死 |
| 缺文本层 PDF | `pdftotext`/`pdftoppm` 提取，来源标识别方式 |
| 无渲染器（rsvg/inkscape/chromium） | 保留可编辑 SVG，export_files 记 `failed+reason`，status=partial，不伪造 PNG/PDF |
| 缺中文字体 | 英文在前/中文入 evidence_map，或记录替换字体；无法嵌入则 `font_check=none` 并写 uncertainty |
| 材料缺失/矛盾 | 写 uncertainty；不确定的实体/译文不画或标「推测」，绝不编造基因名/浓度/时间点/单位 |
| 超限文件（>2MB） | 跳过并记 degradations |
| 坏 JSON/坏编码 | 捕获记 errors/degradations，继续处理其余材料 |

所有 limitations 写入 `uncertainty` 与 `change_log`，不得在 result.json 冒充
完成；不伪造评测分数、运行结果、DOI、引用。
