# 交付清单与评分维度对照（figure-style-unifier）

本清单把题目四个评分维度逐条映射到「要做什么、留下什么证据、怎么自检」。
收尾阶段逐条勾选，任一未通过不得置 `status=complete`。

## 维度 1：指定对象和素材用对

- [ ] 已读 `/input/case.json` 与全部材料路径，未凭文件名或领域标签脑补
- [ ] 指定对象全部进入 figure_spec，`counts` 与材料逐项相等
- [ ] 每个素材在 asset_mapping 登记 asset_id + locator + quote + applies_to
- [ ] 证据：`asset_mapping.assets`、`figures[].source_ref`、`evidence_map`

## 维度 2：系列图画法/配色/字体统一

- [ ] 全系列共享同一 visual_contract，无单图私改
- [ ] 每个 object class 只有一套 shape/fill/stroke/icon
- [ ] 生图提示词风格块逐字相同，内容块仅随图变
- [ ] 证据：`visual_contract.object_classes`、`palette`、`typography`

## 维度 3：内容保留完整准确

- [ ] 生成前后核对 preserve：对象/标签/方向/版式方向/数量不变
- [ ] 未新增/删除/改名材料中不存在的对象、浓度、时间点、单位
- [ ] fidelity_matrix 覆盖每张图的 object/quantity/direction/layout/label 五类
- [ ] 关键图元带 evidence_id，可指回 evidence_map（locator + 逐字 quote）
- [ ] 证据：`fidelity_matrix`、`evidence_map`、spec 的 `preserve`

## 维度 4：图稿与配置符合交付

- [ ] 每张图产出可编辑 SVG + PNG 预览（PNG 由生图模型产出）
- [ ] result.json 合法，含 case_id，回填 output_contract 全部字段
- [ ] `python -B scripts/main.py validate ...` 退出码 0
- [ ] status 诚实：有产物且校验通过才 complete

## 交付前硬性自检

```bash
python -B scripts/selftest.py          # 必须退出码 0
python -B scripts/main.py --help       # 退出码 0
python -B scripts/main.py validate --input /input \
  --result /app/output/result.json --output-dir /app/output   # 退出码 0
```

## 降级判定（缺数据/缺软件时）

| 情况 | 处理 | status |
|---|---|---|
| 无 /input/case.json 或空输入 | 骨架 + errors 说明缺口 | insufficient_evidence |
| case.json 坏 JSON / 坏编码 | 记录 errors/degradations，继续处理其余 | partial |
| 材料缺文本层 | OCR/视觉识读，sources 标需人工复核 | partial |
| 生图模型失败 | 保留 SVG，PNG 标 failed+reason，不伪造 | partial |
| 对象/数量矛盾 | 两条都记 evidence_map（conflict），写 uncertainty | partial |

所有 limitations 进 `uncertainty` 与 `change_log`；不编造对象名、数值、DOI、评测分数
或未完成的软件检查。
