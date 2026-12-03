# 文字修正与中英双语排版规范

> 目标：把「文字理解」留给 Agent（读原文、判对错、定译法），把「机械排版」交给
> 脚本（`build`），保证同一份 `text_model.json` 可确定性重绘。本文是逐条可复核的
> 规则，不是示例答案。

## 1. 先抽取，再假设

- 输入 SVG 用 `python scripts/main.py extract` 注入 `data-eid` 并抽取全部 `<text>`
  （含 tspan），生成 `text_inventory.json` 与 `text_model.json` 模板。
- **逐字读取 `text_inventory.json` 的 `original_text`，禁止凭文件名或领域标签脑补
  文字、单位、浓度、基因名。**
- 输入是 PNG/JPG/PDF（无文本层）时 `extract` 标记 `ocr_needed`，用视觉识读/OCR
  补文字与坐标，`evidence.basis="ocr"`，sources 标「OCR 识别，需人工复核」。
- 位图输入在 `text_model.json` 的每个 edit 里填显式 `x/y/font_size/anchor/fill`，
  `build` 用 `--raster` 生成「内嵌位图 + text-overlay」的可编辑 SVG。

## 2. 文字修正规则（每条写 issue_kind，且给 locator + 逐字 quote）

| issue_kind | 检查点 | 示例（仅示意） |
|---|---|---|
| `typo` | 错别字、形近字 | 形近字替换，逐字写清 |
| `spelling` | 英文拼写 | `Recetor` → `Receptor` |
| `unit` | 单位符号、大小写、量纲 | `(C)` → `(°C)`、`um` → `μm` |
| `subscript` | 化学式/指数下标 | `CO2` → `CO₂`（或 segments 下标） |
| `superscript` | 指数上标 | `10^3` → `10³`（或 segments 上标） |
| `italic` | 基因斜体/蛋白正体 | 基因名斜体；蛋白、缩写正体；与全图一致 |
| `gene_symbol` | 基因符号格式 | `PDL1` → `PD-L1`（按物种/权威命名） |
| `naming` | 术语命名规范 | 同一概念全图统一译名 |
| `consistency` | 全图一致性 | 同一量同写法的标签统一 |
| `punctuation` | 中英标点、全半角 | 中文全角、英文半角；数值与单位间空格 |
| `spacing` | 数字单位间距、中英间距 | 数值与单位半角空格，中英文间适当留白 |
| `term` | 术语/译名 | 首现给缩写全称 |
| `translation_quality` | 既有译文质量 | 错译、直译不当改标准术语 |
| `missing` | 缺失标签 | 图内应标未标（显式记录，不臆造数值） |
| `none` | 无错（显式负向核验） | 不改动，不静默 |

不确定的改动写 `pending_human`；不编造基因名/浓度/时间点/单位。`segments` 与
Unicode 上下标（`CO₂`/`10³`）二选一，不要同一元素两处下标。

## 3. 双语排版规则

每个 edit 的结构化字段（模板已由 extract 落盘，Agent 只需填值）：

```json
{
  "eid": "e0001",
  "role": "axis_label",
  "original_text": "温度 (C)",
  "corrected_text": "温度 (°C)",
  "issue_kind": "unit",
  "correction_note": "摄氏度符号",
  "segments": null,
  "translation": {"lang": "en", "text": "Temperature (°C)",
                  "term_kind": "unit", "protected": false},
  "bilingual_mode": "line_below",
  "font_size_ratio": 0.78,
  "evidence": {"id": "ev-001", "locator": "source.svg#e0001",
               "quote": "温度 (C)", "basis": "text"}
}
```

- **主语言保持原位置、原字号、原颜色**；副语言用 `bilingual_mode` 决定排法。
- `line_below`/`line_above`：副语言另起一行，字号约为主行 0.75–0.8 倍（
  `font_size_ratio`），用较浅灰 `#444` 区分层级；`inline`/`bracket`：同行并列/括注，
  适合短标签。
- 中文副行字体回退链：`Noto Sans CJK SC, Source Han Sans SC, WenQuanYi Micro Hei,
  Microsoft YaHei, PingFang SC, sans-serif`；缺字体在 `uncertainty` 记录并保留回退链。
- **只改文字、不移动几何**：只改 `<text>` 内容/新增 tspan，不改箭头、路径、坐标、
  配色；`build` 对「仅翻译不修正」的元素保留原 tspan（原下标/斜体不破坏）。
- 溢出处理：副行过长先缩写（保留术语标准形），再考虑 `inline`/`bracket`；不缩主
  行字号到不可读，不删科学信息。

## 4. 保护符号规则（不译、不改写）

以下类别 `term_kind="protected_symbol"` 且 `protected=true`，译文必须原样保留：

- 基因符号（如 `TP53`、`PD-L1`、`EGFR`）——首写可给物种，但不翻译。
- 蛋白质符号、化合物缩写、化学式（`CO₂`、`H₂O₂`）。
- 单位符号（`°C`、`μm`、`mol/L`，若术语本地化则记 `term_kind="unit"` 并显式说明）。
- 品牌/试剂/仪器型号、专有名词缩写（`qPCR`、`ELISA`、`FACS`）。

`lint` 强校验：`protected=true` 时 `translation.text` 必须包含原文保护符号。

## 5. 译法分类（term_kind）

| term_kind | 含义 | 处理 |
|---|---|---|
| `standard_term` | 领域标准术语 | 用权威译名，非字面直译 |
| `protected_symbol` | 基因/蛋白质/缩写 | 不译，原样保留 |
| `literal` | 普通字面词 | 直译 |
| `unit` | 单位本地化 | 保留符号或按规范本地化，写 note |
| `abbreviation` | 缩写 | 首现给全称，译文用标准缩写 |

## 6. 确定性保证

- `build` 只做 text_model → SVG 的确定性映射；同一 model 两次运行产物逐字节一致。
- 每个 `<text>` 带 `data-eid`/`data-evidence-id`/`data-source-ref`/`data-original`/
  `data-issue-kind`，图面与 `content_map`/`evidence_map` 机器可对。
- 改一处文字只改对应 `<text>`，不整张重画，几何与配色稳定。

## 7. 常见失败模式（务必规避）

- 只交 PNG/PDF、SVG 文字转曲 → 可编辑性归零。
- 把基因名/蛋白缩写翻译成中文、单位量纲写错、下标漏写或混用。
- quote 与源文字不一致（lint 拦截）、`eid` 引用不存在（lint 拦截）。
- 双语副行遮挡数据、副行字号过小不可读、主行字号被压缩。
- 导出件空文件/文本改名 .png/.pdf、status 冒充 complete。
