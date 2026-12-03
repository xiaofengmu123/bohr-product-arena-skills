# 契约与自检清单（contract-checklist）

本清单对应评分维度，交付前逐条勾选；`python -B scripts/selftest.py` 覆盖其中
可机器验证项，语义项需在出图时人工核对。

## A. 输出契约核对（result.json）

- [ ] 已解析 `case.json` 的 `output_contract`，其全部字段原样出现在 result.json
- [ ] 未改字段名、未删未知键；未知字段按类型补 `null`/`[]` 并写入 uncertainty
- [ ] `case_id` 非空（缺失填 `unknown`）
- [ ] `status` 为 `complete/partial/failed` 之一且与实际一致
- [ ] `editable_source_files` 含可编辑 SVG（layers=true、editable_text=true）
- [ ] `export_files` 含真实 PNG/PDF 及 width/height/dpi/color_space/tool
- [ ] `sources` 列出每份材料的路径、locator 与用途
- [ ] `uncertainty` / `pending_human` / `change_log` 非空时逐条有依据
- [ ] 空数组字段在 uncertainty 说明原因，不静默省略

## B. 实际效果（40 分）

- [ ] 走通「材料→图稿→导出→检查」，交付物真实生成而非建议
- [ ] 实体、关系、方向、层级与来源一致（抑制≠激活、上下游不倒置、包含≠并列）
- [ ] 图中不出现材料不存在的基因名/浓度/时间点/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖实体、关系、图例、标注、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条可定位到来源（locator + 逐字 quote）

## C. 使用增益（25 分）

- [ ] 改 figure_spec 重跑 `render` 可重绘
- [ ] SVG 文本为 `<text>` 可编辑，改标签无需整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

## D. 创新增益（15 分）

- [ ] 契约优先：先解析 output_contract，校验顺序 契约→材料→成图→导出→交叉复核
- [ ] 数据表驱动图例（legend 与 entities/edges 同源）
- [ ] `verify` 真实运行并处理 errors/warnings

## E. 可靠体验（10 分）

- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定（确定性布局），异常可识别可处置
- [ ] 缺数据/缺字体/导出失败如实标注，不编造

## F. 生态贡献（10 分）

- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## G. 降级矩阵

| 场景 | 处置 | result.json 标记 |
|---|---|---|
| 空输入目录 | 写合法骨架，status=partial | uncertainty 说明原因 |
| 坏 JSON / 坏编码 | 捕获，case_id=unknown，继续处理其余 | errors/degradations |
| PDF 无文本层 | pdftoppm/OCR | sources 标「OCR 识别，需人工复核」 |
| 无 PNG 渲染器 | 保留 SVG，PNG 记 failed+reason | export_files.status=failed |
| 无矢量渲染器且无 PNG | PDF 记 failed，不伪造 | export_files.status=failed |
| 材料矛盾/缺失 | 不确定实体不画或标「推测」 | uncertainty + pending_human |
| 缺字体 | 找替代并记录，无法嵌入 font_check=none | uncertainty |

## H. 交付前自检命令

```bash
python -B scripts/main.py --help          # 退出码 0
python -B scripts/selftest.py             # 退出码 0
```

自检须在空目录、坏 JSON、完整出图三种场景各通过一次。
