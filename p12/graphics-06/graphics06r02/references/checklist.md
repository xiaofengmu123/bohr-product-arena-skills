# 交付自检清单（逐条勾选，对应评分维度）

`python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
做机器校验；下面清单做科学正确性复核。两条都过才算完成。

## A. 实际效果（40）

- [ ] 走通「数据表 → plot_spec → SVG → PNG/PDF」，不是套模板插画
- [ ] 每个序列的 X/Y 映射、轴归属、图例标签与源表列逐项一致（抑制/激活类关系不适用，但充放不混、容量与 CE 分轴）
- [ ] 图中不出现材料中不存在的圈次、浓度、电流、电压窗口、单位
- [ ] 图例项、配色、marker 与数据表分类/数值逐项一致（图例由 series 驱动）
- [ ] 覆盖轴标题、轴单位、刻度、图例、序列、子图编号等必要图面元素
- [ ] `evidence_map` 每条都有 `locator` + 逐字 `quote`，可独立复核到源列

## B. 使用增益（25）

- [ ] 改数据后能重绘：改 `plot_spec.json` 的 `series[].x/y` 重跑 `render`
- [ ] 输出可编辑 SVG：文本为 `<text>`，改标签不整张重画
- [ ] `change_log` 如实记录人工修改量与返工轮次，不把自动步骤写成人工

## C. 创新增益（15）

- [ ] 「表头 → 列语义 → plot_type → 轴/单位」的抽取方法可说明（见 SKILL.md §4、plot-spec.md）
- [ ] 图例由 series 列表同源驱动（数据表驱动图例，非手工另画）
- [ ] 导出前 `validate` 真实运行（退出码、errors、warnings 都读了）

## D. 可靠体验（10）

- [ ] 按 SKILL.md 步骤可独立完成一次出图，不依赖对话上下文
- [ ] 重复运行产出稳定（确定性布局、固定色板、相同输入 → 相同 spec 骨架）
- [ ] 缺列/缺工具/导出失败时如实标注，不编造数值与结果

## E. 生态贡献（10）

- [ ] SKILL.md 说明、依赖（纯标准库）、路径、边界与维护信息齐全
- [ ] 三图族规范、色板、单位约定、PlotSpec 契约可复用（references/plot-spec.md）
- [ ] `scripts/selftest.py` 可独立复现（合成案例端到端，退出码 0）

## F. 时间预算与早落盘（本版侧重点）

- [ ] 第 0 阶段（前 3 分钟）已落盘 `status=partial` 的 result.json，任何中途失败都留下合法产物
- [ ] `/app/work/state.json` 记录各阶段 checkpoint 与 requests_used/elapsed_seconds
- [ ] 每阶段结束都增量更新 result.json（merge 不覆盖已确认字段）
- [ ] 接近预算上限时立即收尾：置 `status`，把未完成项写入 `uncertainty`/`pending_human`

## G. 降级检查

- [ ] 缺 PDF/数据列 → `uncertainty` 说明，不脑补
- [ ] 缺 SVG 光栅化工具 → `export_files` 记 `failed` + reason，SVG 源文件保留，`status=partial`
- [ ] 列语义是自动识别 → 标注「需人工确认」；不确定的序列不画或标「推测」
- [ ] 冲突数据两个来源都记录并标 `conflict`，不隐藏
