# 评分维度映射与自检清单（contract-checklist）

本清单把本题评分维度逐条映射到执行流程与可验证自检项。交付前逐条勾选，
并运行 `python -B scripts/selftest.py`（退出码 0 通过）。评分权重来自本题
赛道评审口径，GitHub 5 分为提交材料项，需在提交根目录放 `GITHUB_URL.txt`
（第一行写公开链接），本包不代填、不伪造。

## 实际效果（40 分）—— 科学内容与格式逐项一致

- [ ] 走通「材料 → 解析 → 统计 → SVG → 导出」真实链路，不是套模板插画
- [ ] 每组 n 由实际数据行计数得到，`statistics[].n` 与图中 `n=` 标注一致
- [ ] 误差线类型与 `case.json` 或图注声明一致（SD/SEM/CI95 不混用、不写错）
- [ ] 误差线只画在 n≥2 的组上；n=1 不画并写入 uncertainty
- [ ] 柱从 0 基线起；负值处理正确；坐标与单位来自材料或 case 提示
- [ ] 图中不出现材料中不存在的组名/数值/单位/浓度/时间点
- [ ] 图例、配色、n 标注与 `figure_spec.groups` 逐项一致
- [ ] 每条 evidence 有 locator + 逐字 quote，可独立复核

## 使用增益（25 分）—— 可编辑、可复现、可重绘

- [ ] 改 `figure_spec.json` 后重跑 `render` 能重绘，不依赖随机数
- [ ] SVG 分层（background/axes/data/labels），标签为真实 text，可单改不重画
- [ ] 图元带 `data-evidence-id` / `data-source-ref`，可机器复核
- [ ] `change_log` 如实记录每个动作；人工修改量与返工轮次不瞒报

## 创新增益（15 分）—— 方法可说明、可复用

- [ ] 文字/表 → 分组清单的抽取方法在 SKILL.md §5 与 references 中写明
- [ ] 图例与数据同源：legend 文案由 `display_error` + `groups` 自动生成
- [ ] `validate` 真实运行：契约字段回填、SVG 可解析、PNG 头、evidence 完整性都检查

## 可靠体验（10 分）—— 稳定、可诊断、诚实

- [ ] 按 SKILL.md 步骤能独立完成一次出图
- [ ] 同一输入两次运行结果一致（确定性布局、固定 jitter、固定配色）
- [ ] 空输入/坏 JSON/坏编码/缺转换器时如实标注，不编造分数与运行结果

## 生态贡献（10 分）—— 文档与资产可复用

- [ ] SKILL.md 说明、依赖（仅标准库）、路径、边界、维护信息齐全
- [ ] 配色板/误差线规范/导出预设/自检脚本可被其它绘图 Skill 复用
- [ ] 沉淀可分享的案例经验（references），不预写正式测试答案

## result.json 最小契约（必须全部存在）

`case_id`、`status`、`primary_outputs`、`editable_source_files`、`export_files`、
`sources`、`uncertainty`、`pending_human`、`change_log`，以及
`case.json.output_contract` 声明的全部字段（缺值给 `null`/`[]`，不删未知键）。
`status` 三态：`complete`（SVG 有效 + 契约齐 + 导出成功）、`partial`
（部分导出失败或材料不足但已交付 SVG）、`failed`（不可恢复）。
