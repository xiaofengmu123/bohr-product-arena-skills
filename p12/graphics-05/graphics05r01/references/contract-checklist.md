# 输出契约与证据溯源清单

## 1. result.json 字段语义

- `case_id`：来自 case.json，缺失填 `unknown`。
- `status`：`complete`（全部必需产物合格）、`partial`（有产物但有缺口）、`failed`（无法产出）。
- `output_contract`：case.json 中 `output_contract` 的全部键原样回填，缺值填 `null`/`[]`。
- `primary_outputs` / `editable_source_files` / `export_files`：实际生成的产物清单；
  export_files 每项至少含 path、format、tool、note，成功时补 width_px/height_px/dpi/color_space/font_check。
- `audit`：自查统计（checks_run / issues_found / issues_fixed / open_issues / rules）。
- `repair_ledger`：问题→修复动作的流水（issue_id、action、target、before、after、evidence_id）。
- `provenance`：图元到证据的映射（element、kind、evidence_id、source_ref、mapping、confirmed）。
- `evidence_map`：证据本体，结构见 §2。
- `sources`：用到的材料（ref、path、locator、used_for）。
- `uncertainty` / `pending_human` / `errors` / `degradations`：缺口、待人工、错误、降级，禁止静默省略。
- `change_log`：按时间顺序记录动作（scaffold、extract、audit、render、export、merge、manual_fix…）。
- `runtime`：started_at、case_keys（output_contract 的键列表）等运行元信息。

## 2. evidence_map 细结构（本包强化点）

每条的 `observed`（材料侧）与 `required`（标准侧）分离，再由 `decision` 落判决，比平铺写法更可复核：

```json
{
  "id": "ev_001",
  "claim_kind": "peak|axis|phase|legend|layer|export|numeric|relation",
  "claim": "一句话结论",
  "subject": "peak@31.7°|curve_1|legend_item",
  "status": "confirmed|inferred|pending_human|conflict|not_reported",
  "observed": {"value": "...", "basis": "text|measurement|ocr",
               "locator": {"file": "paper.pdf", "page": 3, "anchor": "fig 2"},
               "quote": "逐字原文，可独立核对"},
  "required": {"rule": "A1|B2|... 或自由描述", "reference": "λ=1.5406 Å 或规则出处",
               "value": "期望值", "basis": "standard"},
  "decision": {"verdict": "confirmed|inferred|conflict|pending_human",
               "action": "keep|relabel|redraw|relayer|recolor|re-export|flag",
               "confidence": 0.0, "reason": ""},
  "maps_to": ["pk_1"], "notes": ""
}
```

硬要求：`observed.quote` 与 `observed.locator` 必须都存在，否则 validate 报错；
`basis="ocr"` 时 sources 必须标「OCR 识别，需人工复核」；`status="conflict"` 时两来源都要记录。

## 3. figure_spec 最小结构（render/audit 共用）

```json
{
  "meta": {"title": "", "wavelength_angstrom": 1.5406,
           "x_label": "2θ (°)", "y_label": "Intensity (a.u.)",
           "x_min": 10, "x_max": 80, "y_min": 0, "y_max": null},
  "samples": [{"id": "curve_1", "label": "Sample A", "color": "#1f77b4",
               "style": "line", "offset_y": 0.0, "evidence_id": "ev_001",
               "data": [[2θ, intensity], ...]}],
  "reference_cards": [{"id": "ref_1", "phase": "TiO2 (anatase)", "pdf_no": "PDF#21-1272",
                       "color": "#7f7f7f", "peaks": [{"2theta": 25.28, "d": 3.52,
                       "hkl": "(101)", "I_rel": 100}], "evidence_id": "ev_002"}],
  "peak_labels": [{"id": "pk_1", "curve": "curve_1", "2theta": 25.3, "d": 3.52,
                   "hkl": "(101)", "phase": "anatase", "evidence_id": "ev_001"}],
  "annotations": [{"id": "an_1", "kind": "text", "x": 20, "y": 90, "text": "inset",
                   "evidence_id": "ev_003"}],
  "legend": [{"curve": "curve_1", "label": "Sample A", "color": "#1f77b4"}]
}
```

`data` 为 [2θ, 强度] 点列；`meta.wavelength_angstrom` 缺省 1.5406（Cu Kα）。改 spec 后重跑
`render` 即重绘，保证「数据驱动、可重绘」。

## 4. 交付前硬校验（validate 实现）

1. result.json 可解析，含 case_id、status、output_contract、sources、uncertainty、change_log。
2. output_contract 的键在 result 中全部存在（null/[] 也算存在）。
3. evidence_map 每条有 observed.locator 与 observed.quote。
4. provenance 每条 evidence_id 能在 evidence_map 中找到；找不到则 warning。
5. 声明的产物文件真实存在；SVG 可被 XML 解析；PDF 以 `%PDF-` 开头；PNG 有合法 IHDR 签名。
6. status=complete 时 open_issues 必须为 0 且 primary_outputs 非空。

## 5. 自检（selftest.py）覆盖场景

- 空输入目录：退出码 0，写 status=partial 合法 result.json，不抛异常。
- 坏 JSON/坏编码：捕获写入 errors/degradations，继续处理其余材料。
- 演示 spec 全链路：scaffold → extract → audit → render → export → merge → validate 全绿。
- 重复运行：同一输入两次运行结果一致（确定性布局、固定种子）。
