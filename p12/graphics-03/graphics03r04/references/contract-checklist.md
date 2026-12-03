# 契约检查清单与降级登记表（contract-checklist）

本文件用于逐条核对 `result.json` 契约、产物可打开性，以及缺失/降级时如何显式登记。

## 1. result.json 契约检查

- [ ] `case_id` 存在；缺失填 `"unknown"` 并写入 `uncertainty`
- [ ] `status` ∈ `complete | partial | failed`，语义与产物一致：
  - `complete`：SVG 源文件存在 + 至少一项导出成功 + evidence_map/provenance 已合并
  - `partial`：源文件存在但导出件缺失/部分失败，或证据不完整
  - `failed`：SVG 源文件也不存在，且 errors 说明原因
- [ ] `output_contract` 的全部键已原样回填（缺值给 `[]`，不改名、不删未知键）
- [ ] `primary_outputs` / `editable_source_files` / `export_files` 中每个 `path` 都能在
  `/app/output/` 找到对应文件（validate 会告警缺失引用）
- [ ] `evidence_map` 每条含 `locator` 与 `quote`（缺任一，validate 报 error）
- [ ] `sources` 由 evidence_map 的 `source_ref` 去重生成，含 `used_for`
- [ ] `uncertainty` / `pending_human` / `errors` / `degradations` 在为空数组时语义自洽，
  不为空时每项含原因与影响
- [ ] `change_log` 只追加、含 ISO8601 时间与动作说明
- [ ] `versioning.current_version` 与 spec 的 `meta.version` 一致；`snapshots` 来自
  `/app/work/versions/index.json`

## 2. 产物可打开性

- [ ] SVG：`xml.etree.ElementTree` 可解析；含四层 `layer-*`；图元带 `data-evidence-id`
- [ ] PNG：存在时读取 IHDR 得到宽高 > 0，`font_check="rasterized"`
- [ ] PDF：存在时以 `%PDF-` 开头
- [ ] 缺失的导出件必须在 export_files 标 `failed` + reason，不得伪造

## 3. 降级与不确定性登记表（本版重点）

任何缺失都按下列模板登记，**不编造数值/单位/引用/分数**：

| 场景 | evidence_map 状态 | uncertainty/字段 | 产物处置 |
|-|-|-|-|
| 材料无浓度/时间点/单位 | `not_reported` | 写「未记载，负向核验」 | 图中不画该标注 |
| 需要人工判断的歧义 | `pending_human` | 写影响与待确认项 | 标「推测」或不画 |
| 两来源数值冲突 | `conflict`（都记录） | 写两者与差异 | 保留一个并注明，或都不画 |
| PDF 无文本层 | `basis="ocr"` | sources 标「OCR，需人工复核」 | 照实标注 |
| 缺字体 | — | 记录替换或 `font_check="none"` | 不伪造嵌入 |
| 缺导出渲染器 | — | degradations 记工具缺失 | export_files 记 `failed` |
| 材料缺失/空输入 | — | uncertainty 记缺口 | status=partial/failed |

## 4. 自检命令

```bash
python -B scripts/selftest.py                  # 退出码 0 为通过
python scripts/main.py validate --result /app/output/result.json --output-dir /app/output
```

`validate` 返回 `{"ok": bool, "errors": [...], "warnings": [...]}`；errors 非空必须修复，
warnings 需在 uncertainty/change_log 中说明。
