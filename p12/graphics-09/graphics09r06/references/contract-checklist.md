# 输出契约与自检清单

## 1. result.json 契约

`/app/output/result.json` 必须包含：

- `case_id`：来自 case.json 的 `case_id`/`id`/`challenge_id`/`armiId`；缺失填
  `"unknown"`。
- `status`：`complete | partial | failed | insufficient_evidence | input_error`。
- 题目 `output_contract` 的全部键**原样回填**：缺值填 `null`/`[]`，不改名、不删
  未知键；`output_contract` 本身也原样保留一份。
- 本包增补字段：`primary_outputs`、`editable_source_files`、`export_files`、
  `data_files`、`intermediate_artifacts`、`provenance`、`evidence_map`、
  `sources`、`uncertainty`、`pending_human`、`errors`、`degradations`、
  `change_log`、`runtime`、`digitization`。

各数组为空时必须在对应字段或 `uncertainty` 说明原因，不得静默省略。

## 2. 执行顺序（固定）

1. `python scripts/main.py scaffold` —— 前 3 分钟内先落盘 partial 骨架。
2. `python scripts/main.py extract` —— 发现材料、读图像尺寸、写 plan.json 骨架。
3. 人工/模型读图，填 plan.json 与 evidence_map.json。
4. `python scripts/main.py model --init` —— 由 plan 初始化 figure_model.json。
5. 填 figure_model.json（标定锚点 + 逐点数据 + 像素锚点）。
6. `python scripts/main.py render` —— 生成 figure.svg。
7. `python scripts/main.py export` —— 导出 PNG/PDF。
8. `python scripts/main.py merge` —— 合并证据/模型，写数据文件，置 status。
9. `python scripts/main.py validate` —— 契约与产物校验，修复后回到 6。

## 3. 评分维度对应自检（逐条勾选）

**实际效果（数字化与重绘是否忠实）**

- [ ] 走通「图像 → 标定 → 逐点 → 重绘」，不是套模板画图
- [ ] 每轴 ≥2 个标定锚点，log 轴标定值 >0，标定方向与图一致
- [ ] 每条曲线 ≥2 个点，每个点都有数据坐标与像素锚点
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位
- [ ] 图例项、颜色、线型与曲线一一对应（同源引用 curve_id）
- [ ] 轴标题/单位、刻度标签、子图编号等必要元素齐全
- [ ] `digitization.axis_residuals` 中 rms/max 残差已记录，>6px 已说明原因

**使用增益（可复用、可重绘）**

- [ ] 改 figure_model.json 数据后重跑 render 能确定性重绘
- [ ] 输出 SVG 分层、文本可编辑（text 元素，非整张路径化）
- [ ] curves.csv / curves.json 与图模型同源，不手抄
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（中间表示与可复核）**

- [ ] plan.json（提取计划）先于逐点数字化落盘
- [ ] figure_model.json 是渲染/数据导出/校验的单一事实源
- [ ] 每个图元带 data-evidence-id / data-pixel-*，图元与证据可机器复核
- [ ] 残差复核真实运行（数据坐标 ↔ 像素锚点双向校验）

**可靠体验**

- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定产出（固定 schema、确定性布局）
- [ ] 空输入/坏 JSON/坏编码可降级为合法结果，不崩溃

**生态贡献**

- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 两级中间表示 schema、残差复核、导出预设可复用
- [ ] 不预写正式测试答案，交付前跑 `selftest.py`

## 4. 降级与诚实标注

| 场景 | 处置 |
|---|---|
| 缺 case.json/task.md | status=partial，case_id=unknown，uncertainty 说明 |
| 坏 JSON/坏编码 | 记录到 errors/degradations，继续处理其余材料 |
| PDF 无文本层 | pdftoppm 栅格化，sources 标「OCR/栅格化，需人工复核」 |
| 缺渲染器 | 保留 SVG，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF |
| 材料矛盾/缺失 | 写 uncertainty 或 pending_human；不编造数值 |
| 导出失败 | 不把 failed 条目冒充成功，validate 对 failed 条目只警告不硬报错 |

## 5. 交付前

```bash
python -B scripts/selftest.py          # 退出码 0 为通过
python -B scripts/main.py --help       # 退出码 0
```
