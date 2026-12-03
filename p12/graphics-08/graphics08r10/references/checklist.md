# 交付前逐条检查清单

本清单对应评分维度，提交/交付前逐条勾选；机器自检见 `scripts/selftest.py`。

## 实际效果（40）

- [ ] 走通「材料 → 台账 → 统计 → 成图 → 导出」，非套模板插画
- [ ] 每个分组、数值、误差、n、单位与来源一致（SD≠SEM、误差不放大/缩小、上下界不倒置）
- [ ] 图中不出现材料中不存在的组名/计数/误差/n/单位
- [ ] 误差线类型与 n 在图面明确标注；图例与 series 同源且逐项一致
- [ ] 柱状图基线从零开始；小 n 时个体数据点可见；必要图面元素齐全
- [ ] evidence_map / provenance / content_map 每条可定位到来源，id 均能在 SVG 中找到

## 使用增益（25）

- [ ] 改 figure_model.json 后重跑 `render` 即重绘（渲染只读 model）
- [ ] 输出分层可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

## 创新增益（15）

- [ ] 测量台账 → 统计量 → 图模型三段式抽取方法可说明（SKILL.md §5 与 figure-grammar.md）
- [ ] 纯标准库计算 n/SD/SEM/95%CI，误差语义由列名判定、不由数值反推
- [ ] 纯标准库导出矢量 PDF 与 PNG 兜底；check/validate 真实运行

## 可靠体验（10）

- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 同输入两次运行 SVG/PNG/PDF 字节一致（时间只进 runtime）
- [ ] 缺数据/缺字体/缺渲染器/导出失败时如实标注，不编造

## 生态贡献（10）

- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 配色/误差线/图例/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 契约机械核验

- [ ] `python -B scripts/main.py --help` 退出码 0
- [ ] `python -B scripts/selftest.py` 退出码 0
- [ ] result.json 含 case_id 与题目 output_contract 全部字段（缺失回填 null/[]/{}）
- [ ] figure.svg 可解析、figure.png 有合法 IHDR、figure.pdf 以 `%PDF-` 开头
- [ ] 空输入/坏 JSON/缺数据三种情况各跑一次均不崩溃且落盘合法 result.json
