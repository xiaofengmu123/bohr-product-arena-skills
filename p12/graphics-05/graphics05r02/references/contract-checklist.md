# result.json 契约与证据溯源规范

## 1. 契约回填规则

- 运行时先读 `/input/case.json` 的 `output_contract`，**原样回填全部键**：缺值给
  `null`/`[]`/`{}`，不改名、不删未知键。
- 必含 `case_id`（缺则 `unknown`）与 `status`（`complete | partial | failed |
  insufficient_evidence | input_error`）。
- 附加字段：`primary_outputs`、`editable_source_files`、`export_files`、
  `provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、
  `errors`、`degradations`、`change_log`、`runtime`。数组为空必须在 `uncertainty`
  中说明原因，不得静默省略。

## 2. 证据溯源

- `evidence_map` 每条含 `id`、`claim_kind`、`claim`、`source_ref`、`locator`
  （page/section/anchor）、`quote`（逐字原文）。**缺 locator 或 quote 的，validate
  直接报错**。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写
  推理）、`pending_human`（需人工）、`conflict`（两来源不一致，双记录）、
  `not_reported`（材料未记载，用于显式负向核验）。
- `basis`：`text`（文本/脚本抽取）、`ocr`（OCR/视觉识别，需复核）、`visual`
  （Agent 读图判断）、`synthetic-fix`（脚本自动修复动作）。
- 图元与证据通过 `data-evidence-id` / `data-source-ref` 互指，机器可复核。

## 3. status 判定

- `complete`：figure.svg 已产出且至少一项导出成功，无 `error` 级检查项。
- `partial`：已产出部分产物，或存在降级/待人工项。
- `insufficient_evidence`：无材料文件，无法继续。
- `failed`：关键步骤失败且无可用产物。

## 4. 诚实标注

- 缺 PDF 文本层 → `sources` 标「OCR 识别，需人工复核」；OCR 不可用 → 写
  `pending_human`。
- 缺渲染器 → PNG 用纯标准库光栅化降级并标 `font_check=bitmap-minimal`，PDF 标
  `ok=false` 并写 reason，不伪造产物。
- 不编造基因名/物相/浓度/峰位/单位；缺失写 `not_reported` 或 `pending_human`。
- 所有 limitations 写入 `uncertainty` 与 `change_log`。
