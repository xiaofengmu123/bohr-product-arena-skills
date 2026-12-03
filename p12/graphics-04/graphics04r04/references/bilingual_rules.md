# 文字修正与中英双语排版规范（graphics-04）

本文件给出「发现哪些错、改成什么样、双语怎么排」的可执行规则，供 Agent 在写
`/app/work/edit_spec.json` 时逐条对照。所有修正必须可溯源（locator + quote），
不确定的写 `uncertain` 或 `not_verifiable`，不要猜测。

## 1. 文字修正的类型与判定

| error_kind | 定义 | 示例（原文 → 修正） | 判定依据 |
|---|---|---|---|
| `spelling` | 拼写/错别字 | `Tube Furnance` → `Tube Furnace` | 术语词典/上下文 |
| `terminology` | 术语不一致或误用 | 同一对象两种译名统一为一种 | 全文回扫 + 领域惯例 |
| `formatting` | 大小写、空格、连字符 | `invitro` → `in vitro`；`TiO2` 下标 | 排版规范 |
| `unit` | 单位符号、量纲、格式 | `1050℃` → `1050 °C`；`30min` → `30 min` | SI 规范 |
| `label` | 标签张冠李戴、序号错 | 图例 `a) control` 实际对应 `b)` | 材料对照 |
| `direction` | 方向词错误（仅文字层） | `upstream` ↔ `downstream` 写反 | 材料语义 |

判定顺序：先逐字读原文（`extract` 输出），再定位错误、写修正；**没有证据的改动
一律标 `inferred` 或更低置信度**。同一修正不覆盖原 SVG 里的图形结构，只改 `<text>`。

## 2. 中英双语排版规则

### 2.1 布局模式

- `stack`（默认）：英文主标签在上、中文副标签在下（用 `tspan` 的 `dy` 分行）。
- `inline`：同一行并排，`English (中文)`，用于短标签。

### 2.2 字体

- 英文：`Arial, Helvetica, sans-serif`
- 中文：`'Noto Sans CJK SC','Source Han Sans SC','Microsoft YaHei',sans-serif`
- 字体缺失时不硬编码不存在的字体；在 result.json 的 `uncertainty` 写明替换情况。

### 2.3 字号与间距

- 中文副标签字号为英文的 0.9 倍（`font-size="0.9em"`），行距约 1.25 倍字号。
- 数字与单位之间加半角空格：`1050 °C`、`30 min`、`5 mM`。
- 中英文混排时中文与英文/数字之间不加多余空格（中文排版惯例）。

### 2.4 可编辑性

- 文字必须留在 `<text>` / `<tspan>` 里，**禁止转成 path/outline**。
- 保留原 `<g id="layer-*">` 分层结构；修正后加 `data-edit-id` / `data-confidence`
  便于机器复核。
- 修正后同一输入两次运行产物一致（确定性，不引入随机量）。

## 3. 术语表（terminology）

`edit_spec.json` 里带 `terminology` 数组，每条 `{zh, en, locator, confidence}`：

- 同一中文术语在整张图里只能对应一个英文译名；发现冲突要显式记录。
- 译名没把握 → `confidence: "uncertain"` 并保留原文，写 pending_human，**不发明译名**。

## 4. 常见降级与处置

| 情况 | 处置 |
|---|---|
| 输入是 PNG/JPG 栅格图 | 标 OCR 需求，无法读取的文字写 `not_verifiable`，不猜 |
| SVG 无 `<text>` 层（文字已转曲） | 无法修正，保留原图并写 uncertainty + pending_human |
| 无 SVG 光栅化器 | PNG 用纯标准库白底兜底，`exceptions` 如实说明 |
| 无矢量渲染器 | PDF 用文本层兜底（中文不嵌入），如实标注 |
| 中文字体缺失 | 用 font-discovery 找替代；找不到就写 uncertainty，不伪造字体嵌入 |

## 5. 一句话验收标准

图稿里每一个改动后的文字都能指回「原文 + 位置 + 修正理由」；每一处读不出或拿不准
的文字都显式标注，而不是被静默替换成编造内容。
