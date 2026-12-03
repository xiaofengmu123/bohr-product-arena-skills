# 交付前自检清单（对应评分维度）

收尾前逐条勾选；任何未满足项都要写进 `result.json` 的 `uncertainty` /
`pending_human` / `errors`，不得静默省略。

## 指定对象与素材用对（对象、素材及数量准确落实）

- [ ] 已读实际材料（图稿/说明/素材），未凭文件名或领域标签脑补对象名、数量、关系。
- [ ] 案例指定对象全部进入 `figure_spec.objects`，`counts` 与源材料逐项相等。
- [ ] 每个指定素材登记进 `asset_mapping.assets`，`applies_to` 覆盖要求的图稿。
- [ ] 素材数量、对应图稿与 `stage_mapping` 一致，无遗漏、无多画。

## 系列图风格统一（画法、图标、配色、字体一致）

- [ ] `style_config` 每个 `object class` 只有一套画法/图标/配色。
- [ ] 所有图稿共享同一 `style_config`，未给单图私改令牌（如需差异已写 change_log）。
- [ ] 生图提示词的风格块全系列逐字相同，内容块仅随图变。
- [ ] 跨图核对：同类同色、同关系同端点、同字号同字体、子图编号位置一致。

## 内容保留完整准确（科学内容未被篡改）

- [ ] 每张图生成前后核对 `preserve`：对象 id、标签、关系方向、版式方向、数量。
- [ ] 未新增/删除/改名材料中不存在的对象、浓度、时间点、单位。
- [ ] 每条关键结论/数值/图元有 `evidence_id`，指向 `evidence_map` 条目。

## 图稿与配置符合交付要求

- [ ] 生成实际图稿（可编辑 SVG + PNG 预览），不是只给建议。
- [ ] SVG 可解析、PNG 签名合法、`result.json` 为合法 JSON 且含 `case_id`。
- [ ] `result.json` 回填 `output_contract` 全部字段（缺值用 `null`/`[]`，不改名）。
- [ ] `status` 诚实：`complete` 只在产物齐全且校验通过时使用。

## 可靠性与复用（重复运行稳定、配置可复用）

- [ ] `python -B scripts/selftest.py` 退出码 0。
- [ ] 空输入/坏 JSON 返回合法结果且退出码 0，异常记录到 `errors`/`degradations`。
- [ ] 改 `figure_spec` 后重跑 `render` 可重绘；替换图稿沿用既有 `style_config` 与
  `asset_mapping`。
- [ ] `change_log` 如实记录每轮动作（scaffold/extract/render/finalize）与人工修改量。

## 证据溯源（locator + 逐字 quote）

- [ ] `evidence_map` 每条含 `locator` 与 `quote`，二者缺一即校验报错。
- [ ] `quote` 为来源逐字片段；图片来源标注 `basis=vision` 或 `basis=ocr`。
- [ ] `status` 使用 `confirmed / inferred / pending_human / conflict / not_reported`。
- [ ] 冲突不隐藏：两来源不一致时两者都记并标 `conflict`。
