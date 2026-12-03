# 交付契约与评分维度映射（sci-text-fix-bilingual）

> 本文件是字段级规范与机检口径；平台契约字段名以 `/input/case.json` 的
> `output_contract` 为准，本包逐键回填、不改名、不删未知键、缺值给 `null`/`[]`。

## 1. list-7 七字段

| 字段 | 类型 | 要求 |
|---|---|---|
| `case_id` | string | 原样回填，禁止丢失 |
| `status` | string | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `editable_source` | object | `{path, format:"svg", editable:true, layers[], text_count, sha256}` |
| `export_artifact` | object | `{png:{path,width,height,dpi,engine,text_layer}, pdf:{path,pages,vector,engine}}` |
| `content_map` | array | text / correction / translation 三类条目，见第 2 节 |
| `compliance_checks` | array | 逐项 `{id, required, measured, verdict}` |
| `exceptions` | array | 每条 `{item, reason, impact}`，解释所有降级 |

统一信封：`sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、
`change_log`、`runtime`。本包再增补 `evidence_map`（证据溯源强化）。

## 2. content_map 条目形状（本题专属）

- 文字：`{kind:"text", id, label, role, source{source_id,locator,quote}}`；
  `label` 必须是图中逐字原文。
- 修正：`{kind:"correction", id, target, original, corrected, issue_kind, source{...}}`；
  `original` 与 `corrected` 不得相同；`target` 指向被改的文字元素 id。
- 译文：`{kind:"translation", id, target, source_text, translation, term_kind,
  protected, source{...}}`；`protected=true` 时基因名/蛋白质符号/缩写必须在译文中原样保留。

**id 规则**：`content_map` 与 `evidence_map` 的 `id` 必须能在 SVG 中以
`id` 或 `data-evidence-id` 定位（同一字符串，机器可核对）。

## 3. issue_kind 与 term_kind 取值

`issue_kind`（文字修正分类）：`typo`（错别字）、`spelling`（拼写）、`unit`（单位）、
`naming`（命名规范）、`gene_symbol`（基因符号格式，如 PDL1→PD-L1）、`consistency`
（全图一致性）、`punctuation`（标点）、`translation_quality`（既有译文质量问题）、
`missing`（缺失标签）。

`term_kind`（译文类型）：`standard_term`（领域标准术语，非直译）、
`protected_symbol`（基因/蛋白质/缩写，不译）、`literal`（字面直译，仅普通词）、
`unit`（单位本地化）。

## 4. 证据溯源（本包侧重点）

`evidence_map` 每条必须含 `locator`（结构化定位 page/section/anchor/element-id）与
`quote`（逐字原文），缺任一者 `check` 直接报错。五态：`confirmed` / `inferred` /
`pending_human` / `conflict` / `not_reported`。冲突信息不隐藏；缺失写
`pending_human` 或 `not_reported`，绝不编造。

## 5. 导出件真实性检查

| 产物 | 最低检查 | 常见失败 |
|---|---|---|
| SVG | 纯文本、可 XML 解析、含 `<text>`、有 `<g id="layer-*">` 分层 | 文字转曲、整图位图化 |
| PNG | `\x89PNG\r\n\x1a\n` 魔数 + IHDR 宽高可解 + 非空 | 空文件、0 字节 |
| PDF | `%PDF-` 头 + `/Type /Page` + 页对象 + 页数正确 | 空文件、页数不一致 |

## 6. 评分维度映射

| 维度 | 落点 |
|---|---|
| 实际效果（40） | 真文件交付、修正与译法正确、文字逐字可溯源、保护符号不译、布局/科学内容不篡改 |
| 使用增益（25） | `draft.json` 改后可重跑 build、可编辑 SVG、`change_log` 如实记录、确定性重绘 |
| 创新增益（15） | 图内文字抽取方法可说明、修正/译文同源驱动图面、`check`/`selfcheck` 真实运行 |
| 可靠体验（10） | 空输入/坏 JSON/缺字体/缺渲染器均诚实降级、两次运行一致、退出码恒 0 |
| 生态贡献（10） | 契约卡、修正分类词表、保护符号规则、双语排版规范可复用 |
| GitHub 链接（5） | 提交目录根放置 `GITHUB_URL.txt` |

## 7. 自检口径

- [ ] `result.json` 可解析，七字段 + 信封 + `evidence_map` 齐全，`case_id` 一致。
- [ ] SVG 有可编辑 `<text>` 与分层；`content_map`/`evidence_map` id 与 SVG 一一对应。
- [ ] 每条修正/译文有 `locator + quote`，`quote` 在材料文字池逐字命中。
- [ ] 基因名/蛋白质符号/缩写未在译文中被改写（`protected_symbols_kept`）。
- [ ] 无 fail 的 compliance_checks；`exceptions` 能解释所有降级。
- [ ] 同一输入连续两次 build，SVG/PNG/PDF 逐字节一致（时间只进 `runtime`）。
