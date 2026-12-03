# 输出契约与自检清单（contract-checklist）

交付前逐条勾选。`scripts/main.py validate` 负责机器项，`scripts/selftest.py` 负责
端到端复现；本清单把评分维度拆成可执行检查项，人工与机器共用同一口径。

## A. 实际效果（材料 → 图稿 → 导出）

- [ ] 走通「材料 → 补丁/规格 → 可编辑 SVG → 导出」，不是套模板插画。
- [ ] 每个实体、关系、方向、层级与来源一致：抑制≠激活、上下游不倒置、包含≠并列。
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位。
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致（swatch 与 entity fill 同源）。
- [ ] 覆盖实体、关系、图例、标注、单位、子图编号等必要图面元素。
- [ ] `provenance` / `evidence_map` 每条都能定位到来源（locator + 逐字 quote）。

## B. 使用增益（可编辑、可重绘、可复核）

- [ ] 数据改动后能重绘：改 `figure_spec.json` 重跑 `render` 得到一致布局。
- [ ] 输出可编辑 SVG：改标签只需 `patch` 定点替换，不整张重画。
- [ ] `change_log` 如实记录修改量与返工轮次（success/fail 计数）。

## C. 创新增益（方法可说明、图例同源、校验真实运行）

- [ ] 文字描述 → 实体关系清单的抽取方法可说明（见 SKILL.md §5/§6）。
- [ ] 数据表驱动图例重绘（legend 与 entities 同源，一个 kind 一个 swatch）。
- [ ] 导出前合规检查（`validate`）真实运行，非纸面声明。

## D. 可靠体验（可独立出图、稳定复现、诚实标注）

- [ ] 按 SKILL.md 步骤可独立完成一次出图。
- [ ] 重复运行稳定：同一输入两次产物逐字节一致（`selftest.py` 验证）。
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造。

## E. 生态贡献（文档、复用件、沉淀）

- [ ] 说明、依赖、路径、边界与维护信息齐全（SKILL.md + references）。
- [ ] 模板/配色/图例规范/导出预设可复用（figure-grammar.md）。
- [ ] 沉淀可分享案例与经验，不预写正式答案、不伪造评测分数。

## 输出契约必需字段

`/app/output/result.json` 必须包含（题目 `output_contract` 的全部键 + 本包增补）：

- `case_id`：缺失填 `unknown`。
- `status`：`complete | partial | failed | insufficient_evidence | input_error`。
- `primary_outputs`：主产物路径列表。
- `editable_source_files`：可编辑源文件（SVG，`layers=true`）。
- `export_files`：PNG/PDF 记录（含 `status`、`tool`、失败 `reason`）。
- `provenance`：元素级溯源（element/kind/evidence_id/source_ref/mapping/version/confirmed）。
- `evidence_map`：证据映射（id/claim_kind/claim/source_ref/locator/quote/status/basis/maps_to）。
- `sources`：来源清单（ref/path/locator/used_for）。
- `uncertainty`：不确定项（item/reason/impact/mitigation）。
- `pending_human`、`errors`、`degradations`：异常与待办，空数组也要显式存在并说明。
- `change_log`：动作序列（step/action/detail/version）。
- `version_history`：版本父子关系（version/input/output/action/parent）。
- `runtime`：`case_keys`、`task_keys`、`deterministic=true`。

数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。
