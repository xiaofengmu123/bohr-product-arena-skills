# 输出契约、评分维度对齐与自检清单

## 1. result.json 契约

`/app/output/result.json` 必须包含：

- `case_id`：来自 case.json 的 `case_id`/`id`/`challenge_id`/`armiId`；缺失填
  `"unknown"`。
- `status`：`complete | partial | failed | insufficient_evidence | input_error`。
- 题目 `output_contract` 的全部键**原样回填**：缺值填 `null`/`[]`，不改名、不删
  未知键；`output_contract` 本身也原样保留一份。
- 本包增补字段：`primary_outputs`、`editable_source_files`、`export_files`、
  `data_files`、`intermediate_artifacts`、`provenance`、`evidence_map`、`sources`、
  `uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、
  `runtime`、`digitization`、`scorecard`。

各数组为空时必须在对应字段或 `uncertainty` 说明原因，不得静默省略。

## 2. 执行顺序（固定）

1. `python scripts/main.py scaffold` —— 前 3 分钟内先落盘 partial 骨架。
2. `python scripts/main.py extract` —— 发现材料、读图像尺寸、写 plan.json 骨架。
3. 读实际图像，填 plan.json 与 evidence_map.json。
4. `python scripts/main.py model --init` —— 由 plan 初始化 figure_model.json。
5. 填 figure_model.json（标定锚点 + 逐点数据 + 像素锚点 + y_axis）。
6. `python scripts/main.py render` —— 生成 figure.svg。
7. `python scripts/main.py export` —— 导出 PNG/PDF。
8. `python scripts/main.py scorecard` —— 生成评分维度对齐自审（迭代期查看）。
9. `python scripts/main.py merge` —— 合并证据/模型，写数据文件与 scorecard，置 status。
10. `python scripts/main.py validate` —— 契约与产物校验，修复后回到 6。

## 3. 评分维度对齐（本版核心变体）

本包把五大评分维度逐条映射到「流程环节 → 自检项 → result.json 证据字段」，
并由 `main.py scorecard` 对实际产物**真实求值**（pass/fail），写入
`/app/output/scorecard.json` 与 `result.json.scorecard`，而非静态清单。

| 维度（权重） | 检查点 | 流程环节 | 自检/证据字段 |
|---|---|---|---|
| 实际效果（40） | 图→标定→逐点→重绘→导出链路 | extract→model→render→export | primary_outputs/export_files |
| | 每轴 ≥2 标定锚点、log>0 | plan→model | axes.*.calibration |
| | 每曲线 ≥2 点、点有坐标+像素锚点 | model | curves[].points[] |
| | 数据点落在标定范围内 | model→validate | digitization.coverage |
| | 图例与曲线一一对应 | model→render | legend / SVG legend |
| | 残差量化且 ≤6px（否则说明） | model→validate | digitization.axis_residuals |
| | 轴标题/单位/刻度齐全 | plan→model→render | axes / SVG axis |
| 使用增益（25） | 改模型重跑 render 确定性重绘 | render | figure_model.json |
| | SVG 分层、文本可编辑 | render | figure.svg 元素 |
| | curves.csv/json 与模型同源 | merge | data_files |
| | change_log 记录返工 | 全流程 | change_log |
| | 导出可用或诚实失败 | export | export_files |
| 创新增益（15） | plan.json 先于逐点落盘 | extract | plan.json |
| | figure_model.json 单一事实源 | model→render→validate | figure_model.json |
| | 图元-证据互指可机器复核 | render | SVG data-* |
| | 残差/覆盖复核真实运行 | validate | digitization.* |
| | scorecard 维度对齐自审 | scorecard | result.json.scorecard |
| 可靠体验（10） | 空输入/坏 JSON 降级不崩溃 | scaffold | case_id/errors |
| | 重复运行稳定、幂等 init | 全流程 | change_log/runtime |
| | 缺软件/缺数据如实标注 | export/merge | uncertainty/degradations |
| 生态贡献（10） | 说明/依赖/路径/边界齐全 | SKILL.md + refs | 文档 |
| | schema/导出预设/scorecard 可复用 | 全流程 | schema/references |
| | 交付前跑 selftest.py | 交付 | scripts/selftest.py |

## 4. 逐条自检（可勾选）

**实际效果**

- [ ] 走通「图像 → 标定 → 逐点 → 重绘」，不是套模板画图
- [ ] 每轴 ≥2 标定锚点；log 轴值 >0；标定方向与图一致
- [ ] 每条曲线 ≥2 点，每点有数据坐标与像素锚点
- [ ] 数据点落在标定范围内，越界点已核查
- [ ] 图例、颜色、线型与曲线一一对应（同源引用 curve_id）
- [ ] 双 y 轴（如有）曲线各自声明 y_axis 且 y2 标定齐全
- [ ] 轴标题/单位、刻度标签齐全；残差 rms/max 已记录，>6px 已说明

**使用增益**

- [ ] 改 figure_model.json 后重跑 render 确定性重绘
- [ ] SVG 分层、文本可编辑（text 元素，非整张路径化）
- [ ] curves.csv / curves.json 与图模型同源，不手抄
- [ ] change_log 如实记录动作与返工轮次

**创新增益**

- [ ] plan.json 先于逐点数字化落盘
- [ ] figure_model.json 是渲染/导出/校验/scorecard 单一事实源
- [ ] 图元带 data-evidence-id / data-pixel-*，可机器复核
- [ ] 残差/覆盖/单调性复核真实运行
- [ ] scorecard.json 与 result.json.scorecard 已生成

**可靠体验**

- [ ] 按 SKILL.md 可独立完成一次出图
- [ ] 空输入/坏 JSON/坏编码降级为合法结果，不崩溃
- [ ] 缺软件/缺数据如实标注，不编造

**生态贡献**

- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 中间表示 schema、导出预设、scorecard 可复用
- [ ] 交付前 `python -B scripts/selftest.py` 退出码 0

## 5. 降级与诚实标注

| 场景 | 处置 |
|---|---|
| 缺 case.json/task.md | status=partial，case_id=unknown，uncertainty 说明 |
| 坏 JSON/坏编码 | 记录 errors/degradations，继续处理其余材料 |
| PDF 无文本层 | pdftoppm 栅格化，sources 标「栅格化，需人工复核」 |
| 缺渲染器 | 保留 SVG，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF |
| 材料矛盾/缺失 | 写 uncertainty 或 pending_human；不编造数值 |
| 导出失败 | failed 条目不冒充成功；validate 对 failed 只警告不硬报错 |

## 6. 交付前

```bash
python -B scripts/selftest.py          # 退出码 0 为通过
python -B scripts/main.py --help       # 退出码 0
```
