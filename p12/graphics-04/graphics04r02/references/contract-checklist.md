# 输出契约与交付前检查清单

## 1. result.json 契约

`scaffold` 先落盘 `status=partial` 的合法骨架；`merge` 合并 evidence/provenance 后按实际完成度置 status。

**必含字段**：`case_id`、`status`、`primary_outputs`、`editable_source_files`、`export_files`、`provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。

**status 语义**：
- `complete`：有证据、有可编辑源文件、无阻断错误；
- `partial`：任一环节降级但产物尚可交付；
- `failed`：核心产物缺失且无法恢复。

**output_contract 回填**：`case.json` 的 `output_contract`（`required_fields` 或字段名）必须全部出现在 result.json；缺失给 `null`/`[]`，不改名、不删未知键。`runtime.contract_keys` 记录已回填字段名。

## 2. evidence_map 条目必填

`id`、`claim_kind`、`claim`、`source_ref`、`locator`、`quote`、`status`、`basis`、`maps_to`。缺 `locator` 或 `quote` 时 `validate` 报错。

## 3. 文件产物清单

| 文件 | 要求 |
|-|-|
| `/app/output/result.json` | 合法 JSON，含上述全部字段 |
| `/app/output/figure.svg` | 可被 XML 解析，含 `<text>`/`<tspan>`，文本可编辑 |
| `/app/output/figure.png` | 若导出成功：PNG 头合法，宽高/DIP 来自真实解析 |
| `/app/output/figure.pdf` | 若导出成功：以 `%PDF-` 开头 |

## 4. 交付前自检（逐条）

- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output` 无 error
- [ ] SVG 可被 XML 解析，`data-evidence-id` 数量与 evidence_map 对应
- [ ] 每条 evidence 有 locator + 逐字 quote
- [ ] 空数组已在 uncertainty 说明原因
- [ ] 无编造数值/单位/引用；限制项已写 uncertainty 与 change_log

## 5. 异常处置对照

| 场景 | 处置 |
|-|-|
| 空输入目录 | 退出码 0，`case_id=unknown`，status=partial，uncertainty 说明 |
| 坏 JSON/坏编码 | 容错降级为 `{}`，写 errors/degradations，继续处理其余材料 |
| 缺 pdftotext | 标「pdftotext 不可用」，PDF 文本层转 OCR/视觉复核 |
| 位图无文本层 | 标 OCR 需要，不伪造文本层 |
| 无导出器 | export_files 记 `status=failed`+reason，保留 SVG，status=partial |
| 缺 CJK 字体 | 记录替换或 `font_check="none"`，写 uncertainty |
