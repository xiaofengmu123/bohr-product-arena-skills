# 交付清单与评分维度映射（contract-checklist）

本清单在「复核收尾」阶段逐条勾选；每一条都可回指 `result.json` 的字段或 `scripts/main.py validate` 的退出码。

## 1. 指定对象与素材用对

- [ ] 已读 `/input` 实际材料（case.json、task.md、图稿/素材），未凭文件名/领域标签脑补对象名、数量、关系。
- [ ] 指定对象全部写入 figure_spec 的 `objects`，`counts` 与材料逐项相等（validate 自动核验）。
- [ ] 每个素材在 asset_mapping 登记 `asset_id + locator + quote + basis`，`applies_to` 覆盖要求的图稿。
- [ ] 材料未给出的对象/浓度/时间点/单位以 `not_reported` 显式负向核验，不静默省略。

## 2. 系列图风格统一

- [ ] 每个 `object class` 在 style_config 只有一套 `shape/fill/stroke/text_fill`。
- [ ] 所有图稿共享同一 style_config；单图差异写入 change_log 并说明理由。
- [ ] 生图提示词的风格块逐字相同，内容块仅随 figure_spec 变化（`main.py prompt` 可输出比对）。

## 3. 内容保留完整准确

- [ ] 生成前后核对每张图的 `preserve`：对象、标签、关系方向、版式方向、数量不变。
- [ ] 未新增/删除/改名材料不存在的对象或数值。
- [ ] 每个关键图元带 `data-evidence-id`，可指回 evidence_map 的 `locator + quote`。

## 4. 图稿与配置符合交付

- [ ] 实际产出可编辑 SVG + PNG 预览（PNG 失败则如实降级，保留 SVG）。
- [ ] `/app/output/result.json` 合法，含 case_id，且回填 output_contract **全部**字段（缺值给 null/[]，不改名、不删未知键）。
- [ ] `python scripts/main.py validate ...` 退出码 0；`status` 诚实（complete 仅在无错误、无阻断性 uncertainty 时）。

## 5. 可靠复用与降级

- [ ] `python -B scripts/selftest.py` 退出码 0（空输入/坏 JSON/全链路/确定性）。
- [ ] 空输入 → `insufficient_evidence` + 缺口；坏 JSON → 记录 errors 且进程不崩溃；重复运行结果一致。
- [ ] 改 spec 重跑 render 可重绘；替换图稿沿用既有 style_config 与 asset_mapping。
- [ ] 缺数据/缺软件时如实标注 `degradations`/`limitations`/`uncertainty`，不编造对象、数值或未完成的软件检查，不伪造评测分数。

## 6. 阻断性判定

`uncertainty` 或 `pending_human` 中带 `blocking=true` 的条目，以及任何 validate 错误，都会把 status 降为 `partial`。最终 status 与 `_validation` 一起写入 result.json，供评审复核。

## 7. 常见降级记录样例（写入 uncertainty/degradations）

- OCR/视觉识读：`degradations: [{code:"ocr_basis", detail:"材料无文本层，采用视觉识读，需人工复核"}]`
- 字体缺失：`degradations: [{code:"font_substituted", detail:"Arial 不可用，替换为系统无衬线"}]`
- 生图失败：`primary_outputs` 记 failed+reason，`status=partial`，不伪造 PNG。
