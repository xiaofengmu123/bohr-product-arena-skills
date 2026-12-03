# 交付清单（contract-checklist）

收尾阶段逐条核对；全部通过才置 `status=complete`。任何一条不满足都要在
`uncertainty`/`errors` 说明并保持 `partial`（或更低状态），不得静默省略。

## A. 输入已读、未脑补

- [ ] `inventory.json` 已覆盖 `/input` 全部材料（含子路径、类别、字节数）
- [ ] 每张源图/源文的对象名、数量、关系、方向、浓度、时间点、单位均来自逐字原文
- [ ] 图像/无文本层 PDF 已标 `basis=vision` 或 `basis=ocr`，OCR 结果注明需复核

## B. 素材与风格（复用性）

- [ ] `asset_mapping.json`：每个案例素材有 `asset_id` + `locator` + `quote` + `visual`
- [ ] `stage_mapping` 的 `applies_to` 覆盖所有要求图稿，无遗漏、无多余
- [ ] `style_config.json`：每个 `object class` 唯一一套 shape/fill/stroke/sw
- [ ] 全系列共用同一 `style_config`；有差异必写 `change_log` 并给理由

## C. 内容保留（不变量）

- [ ] 每图 `figure_spec.preserve` 含 objects/labels/directions/layout_orientation/counts
- [ ] 生成前后逐项比对 `preserve`：对象名、数量、标签、关系方向、版式方向一致
- [ ] 未新增、未删除、未改名材料中不存在的对象/浓度/时间点/单位
- [ ] 关键图元带 `evidence_id`，可指回 `evidence_map` 的 locator + quote

## D. 产物与 result.json（交付契约）

- [ ] `/app/output/` 含每张图的可编辑 SVG（XML 可解析）+ PNG 预览（magic 为 `\x89PNG`）
- [ ] `result.json`：含 `case_id`；`output_contract` 全部字段已原样回填，无改名/删键
- [ ] `primary_outputs` 指向真实存在的文件，`figures` 含 figure_id/source_ref/svg/png
- [ ] `sources`/`uncertainty`/`pending_human`/`errors`/`degradations`/`change_log`/`runtime` 齐备
- [ ] 空数组均已在对应字段或 `uncertainty` 说明原因
- [ ] `status` 诚实：仅当 A–D 全过且 `validate` 退出码 0 才 `complete`

## E. 可靠复用与确定性（10 分档）

- [ ] `python3 -B scripts/selftest.py` 退出码 0
- [ ] 空输入/坏 JSON/坏编码：退出码 0，`errors` 有记录，无裸异常
- [ ] 同输入两次 `render` 产物字节一致；`fingerprint` 仅排除时间戳字段
- [ ] 改 spec 重跑 `render` 可重绘；替换图稿沿用既有 style/asset，不整组重定义
- [ ] `main.py` 缺参数用默认路径 `/input`、`/app/output`、`/app/work`，可无参打印帮助并退出 0

## F. 收尾命令序列（在 Skill 根目录执行）

```bash
python3 -B scripts/selftest.py
python3 scripts/main.py scaffold --input /input --out /app/output --work /app/work
python3 scripts/main.py inspect --input /input --out /app/output --work /app/work
python3 scripts/main.py init --work /app/work
python3 scripts/main.py render --spec /app/work/figure_spec.json \
  --style /app/work/style_config.json --out /app/output
python3 scripts/main.py finalize --input /input \
  --result /app/output/result.json \
  --evidence /app/work/evidence_map.json \
  --assets /app/work/asset_mapping.json \
  --style /app/work/style_config.json \
  --spec /app/work/figure_spec.json --out /app/output
python3 scripts/main.py validate --input /input \
  --result /app/output/result.json --output-dir /app/output
```

`validate` 退出码 0 是「可交付」的必要条件；`selftest` 退出码 0 是「可复用」的
必要条件。两者都满足且 A–E 全过，方可在 `change_log` 记录 `finalize` 并把
`status` 置为 `complete`。
