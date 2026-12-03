# 交付自检与验收清单

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过），并逐条核对本清单。
评分维度与 SKILL.md §6 一致；每条给出「通过标准 / 如何验证」。

## 实际效果（40）

- [ ] 走通「曲线图片 → 数据点 → 可编辑重绘」，不是套模板：`points.csv` 的点数、
      范围与源图一致，`calibration.json` 有真实残差。
- [ ] 数据方向/尺度/单位正确：抑制不写成激活、对数不写成线性、上下游不倒置。
- [ ] 不出现源图中不存在的曲线数、坐标范围、单位、图例项、颜色。
- [ ] 图例、颜色、标记、刻度与数据逐项一致；改 CSV 后 `plot.py` 可复跑。
- [ ] 覆盖轴标签、刻度、单位、图例、曲线、子图编号等必要图面元素。
- [ ] provenance/evidence_map 每条可独立定位到源图（像素坐标或逐字 quote）。

## 使用增益（25）

- [ ] 改数据后能重绘：`plot.py` 只读 `points.csv`，无硬编码数据点。
- [ ] 输出可编辑 SVG（分层），改标签/颜色不整张重画。
- [ ] change_log 如实记录人工修改量与返工轮次（不写「一次成功」）。

## 创新增益（15）

- [ ] 文字描述/图像 → 轴系标定与曲线追踪的方法可说明（references/method.md）。
- [ ] 图例与数据同源：legend 层颜色/标记由 points.csv 的 curve_id 派生。
- [ ] `scripts/main.py validate` 真实运行，校验 SVG/PDF/PNG/CSV 可打开性。

## 可靠体验（10）

- [ ] 按 SKILL.md 步骤可独立完成一次出图；脚本路径用相对路径可执行。
- [ ] 重复运行结果一致（固定随机种子、确定性抽稀与布局）。
- [ ] 缺数据/缺库/导出失败时如实标注 limitations，不编造数值与结果。

## 生态贡献（10）

- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全。
- [ ] 标定/抽稀/图例/导出预设可复用，不预写正式答案。
- [ ] 沉淀可分享的案例与经验（demo/样例不充当隐藏案例答案）。

## 降级决策表

| 场景 | 处置 |
|---|---|
| 缺 case.json | status=insufficient_evidence，result.json 仍落盘 |
| 坏 JSON / 坏编码 | 记录到 errors/degradations，继续处理其余材料 |
| 无刻度/刻度不可辨 | 标定写 uncertainty + pending_human，不置 complete |
| 无 numpy/matplotlib/PIL | PNG 走 main.py pngdecode 标准库路径，其余记 degradation |
| 曲线重叠/遮挡 | 误差带上界写 uncertainty，不强行分曲线 |
| 导出失败 | 保留 SVG/CSV，export_files 记 failed+reason，status=partial |
