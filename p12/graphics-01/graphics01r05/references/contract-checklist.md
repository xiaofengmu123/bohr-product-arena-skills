# 交付检查清单（contract-checklist）

按顺序执行，全部勾选且 `python -B scripts/selftest.py` 退出码 0 才视为可交付。

## A. 骨架与契约（前 3 分钟）

- [ ] 已执行 `scripts/main.py scaffold`，`/app/output/result.json` 存在且 status∈{partial, insufficient_evidence}
- [ ] `_contract.fields` 非空时，每个字段都出现在 result.json 顶层（`contract` 子命令可重放）
- [ ] 契约模板值原样保留，缺失字段按类型给 `null/[]/{}`，未知键未删、未改名
- [ ] change_log 已含 `scaffold`、`contract_backfill` 两条

## B. 材料抽取（3–7 分钟）

- [ ] 已读实际材料（图像用 vision/OCR，PDF 无文本层用 OCR），未脑补对象名/数量/关系/浓度/时间点/单位
- [ ] evidence_map 每条含 locator + 逐字 quote；图片 basis=vision/ocr，OCR 标「需人工复核」
- [ ] 指定对象全部入 figure_spec，counts 与来源逐项相等
- [ ] 每个素材登记 asset_id + locator/quote，stage_mapping 覆盖要求图稿

## C. 生成与渲染（7–12 分钟）

- [ ] `prompts` 输出 prompts.json，且 style_block 全图逐字一致、content_block 随图变化
- [ ] 生图模型实际出 PNG；`render` 产出可编辑 SVG（SVG 可被 XML 解析）
- [ ] 生成前后核对 preserve：对象/标签/方向/版式方向/数量不变
- [ ] SVG 图元带 data-object-id / data-evidence-id，可回指 evidence_map

## D. 校验与收尾（12–15 分钟）

- [ ] `scripts/main.py validate` 退出码 0
- [ ] result.json 含 case_id；status 诚实（产物齐全且校验通过才 complete）
- [ ] primary_outputs 指向的文件全部存在（SVG+PNG）
- [ ] change_log 覆盖七类动作；sources/uncertainty/pending_human/errors/degradations 有值或明确说明为空原因
- [ ] 所有 limitations 写入 uncertainty 与 change_log，无编造数值/引用/运行结果

## E. 交付前

- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON 退出码 0 且记录 errors；重复运行结构一致
- [ ] 文件数 ≤ 14、文本总体积 ≤ 1.2 MB、单文本 ≤ 500 KB（不含运行产生的二进制图稿）
