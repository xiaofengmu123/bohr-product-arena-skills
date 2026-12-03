# 导出检查与 result.json 契约清单

## 1. 导出合规检查项（validate 真实执行）

对 `/app/output/` 下每个产物做机器检查，非空通过才算 `ok`：

| 检查 | 方法 | 失败后果 |
|---|---|---|
| result.json 可解析、顶层为对象 | `json.loads` | error |
| 必要字段齐全 | 键存在性 | error |
| output_contract 全部键回填 | `runtime.contract_keys` 逐一存在 | error |
| 每条 evidence 有 locator + quote | 非空判断 | error |
| provenance 引用的 evidence_id 存在 | 集合成员 | error |
| 主产物文件存在 | `os.path.isfile` | error |
| SVG 可被 XML 解析 | `xml.etree.ElementTree` | error |
| PNG 8 字节签名 `\x89PNG\r\n\x1a\n` + IHDR | 二进制解析 | error |
| PDF 头 `%PDF-` | 二进制前缀 | error |
| export 记录宽高与 PNG IHDR 一致 | 比对 | warning |
| 导出失败但已标 `status=failed` | 记录判断 | warning |

## 2. 导出后端降级链

1. `rsvg-convert`（PNG 按 1600px、白底；PDF 直接转）
2. `inkscape`（`--export-type=png/pdf`）
3. `cairosvg`（Python 模块）
4. 纯标准库回退：`fallback-rasterizer`（PNG，几何图元精确、文本不栅格化）与
   `fallback-pdf-writer`（PDF 1.4，Helvetica 不嵌入、CJK 以方块替代）

每种后端在 export_files 记录 `tool / font_check / status / note`；回退一律
`font_check="none"` 并写 uncertainty。真实参数（宽高）从产物头解析，不编造。

## 3. result.json 字段语义

- `case_id`：缺失填 `unknown`；`status`：`complete|partial|failed`（诚实判定）。
- `primary_outputs`：主 SVG + 所有 `status=ok` 的导出件。
- `editable_source_files`：SVG，注明 layers/editable_text。
- `export_files`：PNG/PDF 及其 `format/width_px/height_px/dpi/color_space/font_check/
  tool/status/note`。
- `provenance`：图元 → evidence → source 的机器可复核映射。
- `evidence_map`：见 figure-grammar.md §8。
- `sources`：材料清单（ref/path/locator/used_for/extraction）。
- `uncertainty`：所有未决、负向核验、降级说明；`pending_human`：需人工项。
- `errors`：`{stage, message, recoverable}`；`degradations`：`{item, fallback, note}`。
- `change_log`：`{time, action, detail}`，如实记录人工修改与返工。
- `runtime`：`started_at/finished_at/duration_seconds/case_keys/contract_keys/
  deterministic/skill_version`。

## 4. 空数组与负向核验

任何数组为空必须在 `uncertainty` 说明原因；「材料无浓度/无时间点」用
`status=not_reported` 显式记录，而不是省略。这是诚实标注的一部分。

## 5. 交付前命令

```bash
python -B scripts/selftest.py   # 退出码 0 才提交
python -B scripts/main.py --help
```
