# 交付自检清单（对应评分维度，逐条勾选）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过），并逐条核对下表。

## 实际效果（科学正确性）

- [ ] 走通「材料 → figure_model → SVG/PDF/PNG」，不是套模板插画
- [ ] 每个面板与来源材料一致：面板编号、文件名、通道、方向不颠倒
- [ ] 比例尺科学正确：`length_um` 与 `pixel_size_um`、`display_scale` 匹配，
      换算公式写入 `figure_model.json` 的 `scale_bar.formula`
- [ ] 图中不出现材料中不存在的基因名/通道/浓度/单位
- [ ] 图例项与 `panels[].channels` 同源，配色与通道名逐项对应
- [ ] `provenance`/`evidence_map` 每条都有 `locator` + 逐字 `quote`，可独立复核

## 使用增益

- [ ] 改数据后能重绘：改 `figure_model.json` 重跑 `render` 即更新
- [ ] SVG 分层可编辑：改标签/文字不整张重画；图元带 `data-*` 溯源属性
- [ ] `change_log` 如实记录人工修改量与返工轮次

## 创新增益

- [ ] 文字/表格 → 结构化事实 → 中间表示的抽取方法可说明（见 figure-model.md）
- [ ] 数据驱动图例重绘：`legend` 与 `channels` 同源，改通道自动更新图例
- [ ] 导出前 `validate` 真实运行（检查证据完整性、SVG 可解析、PDF 魔数、产物存在）

## 可靠体验

- [ ] 按 SKILL.md 步骤可独立完成一次出图（`run` 子命令端到端）
- [ ] 重复运行稳定产出：无随机、固定布局，同一输入两次结果一致
- [ ] 缺数据/缺软件时如实标注，不编造（见降级策略）

## 生态贡献

- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] 通道配色表、比例尺候选集、PDF/PNG 导出预设可复用
- [ ] 沉淀可分享的中间表示规范与经验（不预写正式答案、不伪造评测分数）

## 契约字段核对（result.json）

- [ ] `case_id`：缺失填 `unknown`
- [ ] `status`：`complete | partial | failed`，取值诚实
- [ ] 回填题目 `output_contract` 全部键（不改名、不删未知键，缺值给 `null`/`[]`）
- [ ] `editable_source_files` / `export_files` / `provenance` 存在
- [ ] `sources` / `uncertainty` / `pending_human` / `change_log` / `runtime` 存在
- [ ] 空数组不得静默省略：在 `uncertainty` 中说明原因
