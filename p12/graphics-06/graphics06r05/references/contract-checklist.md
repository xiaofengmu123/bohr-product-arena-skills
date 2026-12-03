# 输出契约与自检清单（contract-checklist）

本 Skill 的核心强化点是**输出契约完整**：`result.json` 必须与 `case.json` 中的
`output_contract` 逐键对齐，且始终携带 `change_log`。`validate` 子命令会实际
运行契约差分与产物可打开性检查，不要只口头宣称「已对齐」。

## 1. 契约字段对齐规则

- 从 `case.json` 递归读取 `output_contract`（可为 dict，或其 `required` /
  `required_fields` / `fields` / `result_fields` 列表）。
- `merge_contract` 保证：契约要求的每个顶层键都出现在 `result.json`；缺失时回填
  `null` 或 `[]`，**不改名、不删未知键、不覆盖已有值**。
- 本包固定增补字段：`case_id`、`status`、`primary_outputs`、
  `editable_source_files`、`export_files`、`provenance`、`evidence_map`、
  `sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、
  `change_log`、`runtime`。
- `change_log` 必须非空列表，逐条含 `time/action/detail`，如实记录 scaffold、
  extract/spec、render、export、merge 各阶段及人工修改轮次；不得伪造。

## 2. 逐条自检清单（对应评分维度，交付前勾选）

**实际效果（40）**
- [ ] 走通「材料 → 数据表解析 → 图型判定 → SVG → 导出」，非模板插画
- [ ] 每个 series 的 x/y 列、方向、图例名与数据表列逐项一致（充放不颠倒、左右轴不串）
- [ ] 图中不出现材料中不存在的数值、单位、时间点
- [ ] 轴标签、图例项、配色、线型与数据表分类和数值一致
- [ ] 覆盖坐标轴、刻度、轴标题、图例、系列等必要图面元素
- [ ] evidence_map 每条含 locator + 逐字 quote，可独立复核

**使用增益（25）**
- [ ] 改数据后重跑 `spec` + `render` 即可重绘
- [ ] 输出可编辑 SVG，改标签/范围只改 spec 不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字/表头 → 列角色 → 图型 的抽取方法可说明（见 figure-grammar.md）
- [ ] 图例与 series 同源（legend 由 series 派生，非二次维护）
- [ ] `validate` 真实运行契约差分与产物可打开性检查

**可靠体验（10）**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行结果确定（无随机、固定配色与布局）
- [ ] 缺数据/缺导出器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 图型判定、配色、图例、导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 3. 交付前命令

```bash
python -B scripts/selftest.py      # 退出码 0 为通过
python -B scripts/main.py validate --input /input --out /app/output \
  --result /app/output/result.json --output-dir /app/output
```

`selftest.py` 会在临时目录合成电池循环数据、空目录、坏 JSON 三种输入各跑一遍，
校验契约字段、证据溯源与 SVG 可解析性；不依赖任何预置测试产物。
