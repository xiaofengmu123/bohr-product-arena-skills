# 勘误与中英双语排版规范（bilingual-rules）

本文件是 SKILL.md §5/§6 的可执行细则，供 Agent 在抽取后、render 前对照填
work_plan.json。规则分「改什么」与「不改什么」两类，违反后者会被视作返工。

## 1. 勘误分类（correction kind）

| kind | 含义 | 依据来源 | 示例 |
|-|-|-|-|
| typo | 错别字/拼写错误 | case 明确指定或原文明显拼写错误 | Temperatur → Temperature |
| terminology | 术语统一 | case 术语表/glossary | Tumor → 肿瘤（按案例约定） |
| unit | 单位规范 | 案例规则或 SI 规范 | µm 误写 um → µm |
| numbering | 编号一致 | 图题/子图/引用对应关系 | 图 2 → 图 1（与正文一致） |
| bilingual | 补齐中/英标注 | glossary 或图中既有对 | 浓度 → 浓度 Concentration |
| spacing | 中西文间距 | 排版规范 | 温度Temperature → 温度 Temperature |
| font | 字体字号统一 | 案例字体规则 | 中文改 CJK 字体 |

只能依据上述来源落盘改动；无来源的改动标 `basis=pending_human` 或 `inferred`
（notes 写推理），绝不虚构。

## 2. 中英双语排版规则

- 中文用 `Noto Sans CJK SC`、`Source Han Sans CN`，英文用 `Arial`、`Noto Sans`；
  SVG `font-family` 写全回退链：`"Noto Sans CJK SC, Source Han Sans CN, Arial, sans-serif"`。
- 中英之间留一个半角空格：`温度 Temperature`；数字与单位之间留半角空格：`50 nm`。
- 单位用国际符号（°C、nm、mM、s、h）；中文语境可用 `℃`，英文语境用 `°C`，同一图内一致。
- 中文用全角标点，英文用半角标点；括号内纯英文时用半角括号。
- 图题格式统一：`图 1 Figure 1`，编号与正文引用一致，不重复、不跳号。
- 只改文字内容与 `font-family`，不改 `x/y/text-anchor/transform` 与几何路径；
  需要改布局时单独在 uncertainty 说明。

## 3. 字号与几何不变原则

- 轴标签 8pt、图例 7–8pt、图题 9–10pt；沿用原图字号，除非案例明确要求。
- 加英文后若文本过长导致溢出，优先缩短英文或调整 `text-anchor`，不改几何；
  无法解决时标 pending_human。
- 颜色、线型、标记、图例项与数据分类逐项一致；改文字不得改配色。

## 4. 证据字段说明

- `locator`：结构化定位（`{"element": "text-3"}` 或 `{"page": 3, "anchor": "…"}`）。
- `quote`：改动前逐字原文，必须是原图中真实存在或 case.json 给出的字符串。
- `status` 五态：
  - `confirmed`：quote 支持该改动；
  - `inferred`：合理推断，notes 写推理链；
  - `pending_human`：需人工决策；
  - `conflict`：两来源不一致，都记录；
  - `not_reported`：材料未记载，用于显式负向核验。
- `basis`：`case_rule`（案例规则）、`glossary`（词表）、`existing_pair`（图中既有对）、
  `inferred`、`pending_human`、`ocr`。

## 5. result.json 顶层字段速查

| 字段 | 语义 |
|-|-|
| case_id / status | 案例标识；complete/partial/failed/insufficient_evidence |
| primary_outputs | 主产物（可编辑 SVG 等），[{path, kind}] |
| editable_source_files | 可编辑源文件，[{path, kind, layers, editable_text}] |
| export_files | PNG/PDF，[{path, format, width_px, height_px, dpi, tool, status}] |
| provenance | 图元级溯源，[{element, evidence_id, source_ref, mapping, confirmed}] |
| evidence_map | 证据链，[{id, claim, locator, quote, status, basis, maps_to}] |
| sources / uncertainty / pending_human / errors / degradations | 来源、缺口、待办、错误、降级 |
| change_log / runtime | 变更审计；started_at 与 case_keys |

所有数组为空时必须在 uncertainty 说明原因；evidence_map 条目缺 locator 或 quote
会使 validate 报错（退出码 1）。
