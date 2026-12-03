# 输出契约与文件检查清单

交付前逐条核对。`result.json` 必须满足 case.json 的 `output_contract` 全部字段 + 本包增补
字段；`export_files` 的导出参数是 `validate` 实测值。

## A. result.json 契约

- [ ] 可被 `json.load` 解析（UTF-8，容忍 BOM）
- [ ] 含 `case_id`（缺失填 `unknown`）与 `status`（五态之一）
- [ ] 含 `output_contract` 的每个字段名，缺值给 `null`/`[]`/`""`，不改名、不删未知键
- [ ] 含 `sources`、`uncertainty`、`change_log`、`pending_human`、`errors`、`degradations`
- [ ] `primary_outputs` / `editable_source_files` / `export_files` 路径指向真实存在的文件
- [ ] 任一数组为空都在 `uncertainty` 里写明原因

## B. 证据溯源

- [ ] `evidence_map` 每条含 `locator` 与逐字 `quote`（缺任一 validate 报错）
- [ ] `status` 五态取值合法，`inferred` 写推理、`conflict` 记录冲突双方
- [ ] `provenance` 与 `evidence_map` 通过 `evidence_id` 互指，图元 `data-evidence-id` 可复核
- [ ] `basis="ocr"` 或 `basis="image"` 的来源在 `sources` 标「需人工复核」

## C. 文件级检查（validate 真实执行）

- [ ] SVG：XML 可解析，有 width/height/viewBox，text 节点可编辑
- [ ] PNG：签名 `\x89PNG`，IHDR 尺寸、pHYs DPI、颜色空间实测并回填
- [ ] PDF：`%PDF-` 头，页数、颜色空间（RGB/CMYK/Gray）、嵌入字体数实测并回填
- [ ] 导出参数与契约要求一致：尺寸、DPI、颜色空间、字体嵌入方式

## D. 诚实性

- [ ] `status=complete` 时 errors/pending_human 为空且有产物；否则降级为 partial
- [ ] 缺数据写 `not_reported`/`pending_human`，不编造基因名/浓度/时间点/单位
- [ ] 缺渲染器时产物标 `tool="stdlib-*-fallback"` 并写 `degradations`，不冒充正常导出
- [ ] `change_log` 记录每步动作与返工轮次，不伪造评测分数与运行结果
