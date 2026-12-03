# 输出契约与交付前检查清单（sci-figure-bilingual-fixer）

> 平台契约字段名以 `/input/case.json` 的 `output_contract` 为准。本包逐键回填、
> 不改名、不删未知键、缺值给 `null`/`[]`/`{}`；找不到契约时用 list-7 兜底。

## 1. list-7 七字段（graphics 赛道平台口径）

| 字段 | 类型 | 要求 |
|-|-|-|
| `case_id` | string | 原样回填，禁止丢失；缺失填 `unknown` |
| `status` | string | `complete`/`partial`/`failed`/`insufficient_evidence`/`input_error` |
| `editable_source` | object | `{path, format:"svg", editable:true, layers[], text_count, sha256}` |
| `export_artifact` | object | `{png:{path,width,height,dpi,engine,text_layer}, pdf:{path,pages,vector,engine}}` |
| `content_map` | array | `text`/`correction`/`translation` 三类条目 |
| `compliance_checks` | array | 逐项 `{id, required, measured, verdict}`（verdict∈pass/fail/warn） |
| `exceptions` | array | 每条 `{item, reason, impact}`，解释所有降级 |

信封字段：`primary_outputs`、`editable_source_files`、`export_files`、`provenance`、
`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、
`change_log`、`runtime`。

## 2. content_map 条目形状（本题专属）

- 文字：`{kind:"text", id, label, role, source{source_id,locator,quote}}`；`label` 为图中逐字原文。
- 修正：`{kind:"correction", id, target, original, corrected, issue_kind, source{...}}`；
  `original != corrected`；`target` 指向被改文字元素 id。
- 译文：`{kind:"translation", id, target, source_text, translation, term_kind, protected, source{...}}`；
  `protected=true` 时基因名/蛋白质符号/缩写必须在译文中原样保留。

**id 规则**：`content_map`/`evidence_map` 的 id 必须能在 SVG 中以 `id` 或
`data-evidence-id` 定位（同一字符串，机器可核对）。

## 3. issue_kind / term_kind 取值

`issue_kind`（修正分类）：`typo`（错别字）、`spelling`（拼写）、`unit`（单位）、
`naming`（命名规范）、`gene_symbol`（基因符号格式）、`subscript`/`italic`（上下标/斜体）、
`consistency`（全图一致性）、`punctuation`（标点）、`mojibake`（乱码）、`translation_quality`、
`missing`（缺失标签）、`none`（无错，显式负向核验）。

`term_kind`（译法类型）：`standard_term`（领域标准术语，非直译）、
`protected_symbol`（基因/蛋白质/缩写，不译）、`literal`（字面直译，仅普通词）、
`unit`（单位本地化）。

## 4. 证据溯源硬约束

`evidence_map` 每条必须含 `locator`（page/section/anchor/element-id）与逐字 `quote`，
缺任一者 `validate` 报错。五态：`confirmed`/`inferred`/`pending_human`/`conflict`/
`not_reported`。冲突不隐藏；缺失写 pending_human 或 not_reported，绝不编造。

## 5. 导出件真实性检查

| 产物 | 最低检查 | 常见失败 |
|-|-|-|
| SVG | 可 XML 解析、含 `<text>`、有 `<g id="layer-*">` 分层 | 文字转曲、整图位图化 |
| PNG | `\x89PNG\r\n\x1a\n` 魔数 + IHDR 宽高可解 + 非空 | 空文件、0 字节、文本改名 .png |
| PDF | `%PDF-` 头 + `/Type /Page` 页对象 + 页数 | 空文件、页数不一致 |

## 6. 鲁棒性自检口径（本版重点）

- [ ] 空输入目录 → 退出码 0，`case_id=unknown`，status=input_error，uncertainty 说明
- [ ] 坏 JSON/坏编码 → 容错降级，errors/degradations 记录，继续处理其余材料
- [ ] 超大文件 → 跳过并写 degradation，不整包失败
- [ ] 坏 SVG → 正则兜底抽字，apply 失败保留最小 SVG 并记录
- [ ] 缺 pdftotext/渲染器/字体 → 如实标注，不伪造产物
- [ ] 同一输入两次 build，产物逐字节一致（时间只进 runtime/change_log）
- [ ] `python -B scripts/selftest.py` 退出码 0

## 7. 评分维度映射

| 维度 | 落点 |
|-|-|
| 实际效果（40） | 真文件交付、修正与译法正确、逐字可溯源、保护符号不译、图形不篡改 |
| 使用增益（25） | plan.json 改后可重跑 apply、可编辑 SVG、change_log 如实、确定性重绘 |
| 创新增益（15） | 三段式中间表示可说明、plan/evidence 同源驱动图面、validate 真实运行 |
| 可靠体验（10） | 空输入/坏 JSON/缺字体/缺渲染器诚实降级、重复运行一致、退出码恒 0 |
| 生态贡献（10） | 契约卡、修正词表、双语排版参数、导出预设可复用 |
| GitHub 链接（5） | 提交目录根放置 `GITHUB_URL.txt` |
