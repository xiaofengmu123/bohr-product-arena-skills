# 交付契约与机检口径（文字修正与中英双语排版）

> 字段名以 `/input/case.json` 的 `output_contract` 为准，本包逐键回填、不改名、
> 不删未知键、缺值给 `null`/`[]`/`{}`。契约缺失时回退到本题「list-7」产物契约。

## 1. list-7 七字段（graphics-04 默认契约）

| 字段 | 类型 | 要求 |
|---|---|---|
| `case_id` | string | 原样回填，禁止丢失或改名 |
| `status` | string | `complete` / `partial` / `failed`（前 3 分钟先落 `partial`） |
| `editable_source` | object | `{path, format:"svg", editable:true, layers:true, text_count, sha256}` |
| `export_artifact` | object | `{png:{path,status,engine,width_px,height_px}, pdf:{path,status,engine}}` |
| `content_map` | array | text / correction / translation 三类条目（见 §2） |
| `compliance_checks` | array | 逐项 `{id, required, measured, verdict}` |
| `exceptions` | array | 逐条 `{item, reason, impact}`，解释所有降级 |

统一信封（本包始终输出）：`primary_outputs`、`editable_source_files`、
`export_files`、`provenance`、`evidence_map`、`sources`、`uncertainty`、
`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。

## 2. content_map 条目形状（本题专属）

- 文字：`{kind:"text", id, label, role, source{source_id, locator, quote}}`；
  `label` 必须是图中逐字原文（来自 `text_inventory` 的 `original_text`）。
- 修正：`{kind:"correction", id, target, original, corrected, issue_kind, note, source}`；
  `target` 指向被改文字元素的 `data-eid`；`original != corrected` 且与 `text` 条目
  的 `label` 一致。
- 译文：`{kind:"translation", id, target, source_text, translation, term_kind,
  protected, lang, source}`；`protected=true` 时基因名/蛋白质符号/缩写必须在
  `translation` 中原样保留。

**id 规则**：`content_map` 的 `id`/`target` 与 `evidence_map` 的 `maps_to` 指向同一
`data-eid` 字符串；渲染后的 SVG 每个 `<text>` 都带 `data-eid`，机器可核对。

## 3. evidence_map（本包侧重点）

每条必须含 `locator`（如 `source.svg#e0001`）与 `quote`（源文字逐字），缺任一者
`lint` 直接报错。`quote` 必须与 `text_inventory` 中该 `eid` 的 `original_text`
逐字一致（lint 强校验，防止伪造）。五态：`confirmed` / `inferred` /
`pending_human` / `conflict` / `not_reported`。冲突不隐藏；缺失写
`pending_human` 或 `not_reported`，绝不编造基因名/浓度/时间点/单位。

## 4. compliance_checks（由 finalize 派生，机器可复核）

| id | required | 判定 |
|---|---|---|
| `svg_parse` | true | 输出 SVG 可 XML 解析 |
| `editable_text` | >=1 | 含真实 `<text>`，文字未转曲 |
| `png_valid` / `pdf_valid` | signature | PNG 有 `\x89PNG`+IHDR；PDF 有 `%PDF-` |
| `content_map_matches_svg` | 每 target 可解析 | correction/translation 的 target 都在 SVG 的 `data-eid` 集合内 |
| `evidence_located` | 每条 locator+quote | evidence_map 无缺失定位 |
| `contract_fields_present` | 全部契约键 | result.json 不缺契约字段 |

## 5. 导出件真实性（最低检查）

| 产物 | 最低检查 | 常见造假/失败 |
|---|---|---|
| SVG | 纯文本、可 XML 解析、含 `<text>`、含 `<g>` 分层 | 文字转曲、整图位图化、空文件改名 |
| PNG | `\x89PNG\r\n\x1a\n` + IHDR 宽高可解 + 非空 | 空文件、0 字节、文本改名 .png |
| PDF | `%PDF-` 头 + 页对象 + 页数正确 | 空文件、页数不一致、文本改名 .pdf |

无渲染器时 `export_files`/`export_artifact` 记 `status:"failed"` + `reason`，写入
`exceptions`，status 置 `partial`；**绝不伪造 PNG/PDF**。

## 6. 评分维度映射

| 维度 | 落点 |
|---|---|
| 实际效果（40） | 真文件交付、修正与译法正确、逐字可溯源、保护符号不译、版面几何不篡改 |
| 使用增益（25） | 改 `text_model.json` 重跑 build 能重绘、可编辑 SVG、change_log 如实记录 |
| 创新增益（15） | data-eid 规范寻址可说明、text_model 单一事实源同源生成图面与 content_map、lint/verify 双段校验真实运行 |
| 可靠体验（10） | 空输入/坏 JSON/缺字体/缺渲染器诚实降级、重跑字节级一致、退出码语义稳定 |
| 生态贡献（10） | 契约卡、修正分类词表、保护符号规则、双语排版规范、导出预设可复用 |
| GitHub 链接（5） | 提交目录根放置 `GITHUB_URL.txt`（第一行公开链接） |

## 7. 提交前逐条自检口径

- [ ] `result.json` 可解析，list-7 七字段 + 信封 + `evidence_map` 齐全，`case_id` 一致。
- [ ] SVG 有可编辑 `<text>` 与分层；`content_map`/`evidence_map` 的 id/target 与 SVG 的
      `data-eid` 一一对应。
- [ ] 每条修正/译文有 `locator + quote`，且 `quote` 在 `text_inventory` 逐字命中。
- [ ] 基因名/蛋白质符号/缩写未在译文中被改写（`protected=true` 且原样保留）。
- [ ] 无 `verdict:"fail"` 的 compliance_checks；`exceptions` 能解释所有降级。
- [ ] 同一输入连续两次 build，SVG 逐字节一致（时间戳只进 `runtime`/`change_log`）。
- [ ] 交付前 `python -B scripts/selftest.py` 退出码 0。
