# 交付清单（contract-checklist）

提交前逐条核对；每项「是」才可置 `status=complete`。无法满足的项写入 `uncertainty`
或 `degradations`，并保持 `status` 诚实。

## A. result.json 契约

- [ ] 含 `case_id`（缺失填 `unknown`）与合法 `status`
- [ ] 原样回填 case.json `output_contract` 全部字段（缺值 `null`/`[]`，未知键不删不改名）
- [ ] 含 `primary_outputs`（至少 SVG；要求 PNG 时含 PNG）、`figures`
- [ ] 含 `asset_mapping` / `style_config` / `figure_model` / `plan` 引用
- [ ] 含 `evidence_map`、`sources`、`uncertainty`、`pending_human`、
      `errors`、`degradations`、`change_log`、`runtime`
- [ ] 数组为空时在对应字段或 `uncertainty` 说明原因
- [ ] `python scripts/main.py validate ...` 退出码 0

## B. 内容正确性

- [ ] 对象名/数量/关系/浓度/时间点/单位均来自实际材料（非脑补）
- [ ] figure_model 对象 `count` 与证据 `count` 之和相等（机器核验）
- [ ] 关系方向、版式方向与对象数量生成前后一致（核对 `preserve`）
- [ ] 未新增/删除/改名材料不存在的对象
- [ ] 每个关键结论/图元带 `evidence_id`，SVG 图元写 `data-object-id`/
      `data-evidence-id`

## C. 风格统一

- [ ] 每个 object class 只有一套画法/图标/配色（style_config 无重复定义）
- [ ] 所有图共享同一 style_config；如需差异已写 change_log
- [ ] plan 各图 style_block 逐字相同（机器核验）
- [ ] 提示词内容块只随图变，不含风格信息

## D. 素材复用

- [ ] 每个素材登记 `asset_id` + `locator` + 逐字 `quote`
- [ ] `stage_mapping` 覆盖案例要求图稿
- [ ] plan 引用的 asset_id 全部已登记（引用闭合，机器核验）
- [ ] 替换图稿时沿用既有 asset_mapping + style_config，不整组重定义

## E. 可复核与可靠复用

- [ ] 三份中间表示（figure_model / style_config / plan）均可被 `validate` 交叉校验
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] 空输入 / 坏 JSON 退出码 0 且记录 errors
- [ ] 同一输入重复运行结果一致（固定排序、确定性布局）
- [ ] 改 figure_model 重跑 `render` 可重绘 SVG

## F. 诚实标注

- [ ] OCR/视觉识读已标注 `basis` 并在 sources 写「需人工复核」
- [ ] 缺字体/生图失败/材料缺失已写 `degradations` 与 `uncertainty`
- [ ] 未伪造评测分数、运行结果、PNG/PDF 产物
