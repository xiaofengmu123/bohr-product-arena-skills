# 自检清单与降级矩阵

交付前逐条勾选；`python -B scripts/selftest.py` 退出码必须为 0。

## 1. 指定对象与素材用对

- [ ] 已读实际材料（图像用 vision/OCR，文本用 utf-8-sig 容错读取），未凭文件名脑补
- [ ] 指定对象全部进 IR，count 与材料逐项相等，label/方向/版式方向与原图一致
- [ ] 每个素材登记 asset_id + locator + 逐字 quote，stage_mapping 覆盖要求图稿

## 2. 系列图风格统一

- [ ] 每个 object class 在 style_config.tokens 只有一套画法/图标/配色/字体
- [ ] 全系列共享同一 style_config；单图差异已写 change_log
- [ ] prompts.json 的 style_block 字节一致（style_block_hash 全系列唯一）

## 3. 内容保留完整准确

- [ ] 生成前后核对 preserve：对象/标签/方向/版式方向/数量不变
- [ ] 未新增/删除/改名材料不存在的对象、浓度、时间点、单位
- [ ] 关键图元带 evidence_id，可指回 evidence_map（SVG 带 data-evidence-id）

## 4. 图稿与配置符合交付

- [ ] 实际出图（SVG + PNG 预览按案例要求），result.json 合法且含 case_id
- [ ] output_contract 全部键原样回填；status 诚实
- [ ] `verify` 退出码 0（有 errors 不得置 complete）

## 5. 可靠复用

- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON 退出码 0 且记录 errors；重复运行结果一致（确定性布局）
- [ ] 改 IR 重跑 render 可重绘；替换图稿沿用既有 style_config 与 asset_mapping

## 6. 降级矩阵

| 情况 | 处理 | 结果标注 |
|---|---|---|
| 输入目录为空 | scaffold 写 insufficient_evidence，列出缺口 | errors/uncertainty |
| case.json 坏 JSON/坏编码 | 容错解析，继续处理其余材料，记录原因 | errors/degradations |
| 材料缺文本层 | 用 OCR/视觉识读，basis=ocr/vision | sources 标「需人工复核」 |
| 缺字体 | 用系统无衬线替代并记录替换 | uncertainty + font_check |
| 生图失败 | 保留 SVG，primary_outputs 记 failed+reason | status=partial |
| 材料缺失/矛盾 | 写 uncertainty；不确定对象不画或标「推测」 | pending_human/uncertainty |
| 缺软件/缺依赖 | 只用标准库；额外工具不可用就跳过并记录 | degradations |

禁止项：编造对象名/数量/浓度/时间点/单位；伪造 PNG/PDF；虚构引用、DOI、数值；
伪造评测分数或未完成的软件检查。
