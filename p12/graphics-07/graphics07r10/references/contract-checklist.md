# 输出契约与自检清单

## 1. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、输出约束（含
  `output_contract`，可能嵌套在 `output_contract` / `output` / `result_schema` 下）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（显微图像、标定元数据）由 case.json 指定路径，通常在 `/input/` 下。

**先读实际文件，再假设**：图像尺寸由 `img_probe` 解析真实字节得到；`μm/px` 只从
case.json / sidecar / TIFF 标签取，不凭文件名脑补。工作目录 `/app/work/`，最终产物
写 `/app/output/`。

## 2. 输出契约（result.json）

必须产出 `/app/output/result.json`。其中：

- **回填 `output_contract` 声明的全部字段**，缺值给 `null`/`[]`，不改名、不删未知键。
- **额外固定字段**（本包健壮性基线）：
  - `case_id`（缺失填 `unknown`）、`status`（`complete|partial|failed`）
  - `primary_outputs`、`editable_source_files`、`export_files`
  - `provenance`、`evidence_map`、`sources`
  - `uncertainty`、`pending_human`、`errors`、`degradations`
  - `change_log`、`runtime`

字段语义：

| 字段 | 语义 |
|---|---|
| `primary_outputs` | 主产物 `figure.svg`（kind=svg） |
| `editable_source_files` | 可编辑分层 SVG，`layers=true`、`editable_text=true` |
| `export_files` | PNG/PDF 导出件，含 `status`、`tool`、`dpi`、尺寸；失败写 `status=failed`+`reason` |
| `provenance` | 每个面板/比例尺图元 → 证据的映射（含 `μm/px` 与 `calibration_source`） |
| `evidence_map` | 每条标定结论的 `locator` + 逐字 `quote` + `status` |
| `sources` | 输入材料清单及用途 |
| `uncertainty` | 缺口/推断/冲突，逐条 `item/reason/impact/mitigation` |
| `change_log` | 每阶段动作与返工轮次 |

数组为空时必须说明原因，不得静默省略（写进 `uncertainty`）。

## 3. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。**前 3 分钟内必须先落盘一版 `result.json`
（`status=partial`），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 命令 | 产物 |
|-|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | `main.py scaffold` | result.json(partial) |
| 1 标定 | 3–7 min | ≤20 | `main.py calibrate` | calibration.json + evidence_map.json |
| 2 成图导出 | 7–12 min | ≤20 | `main.py render` + `main.py export` | figure.svg + assets/ + PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤16 | `main.py validate` + `main.py merge` | 终版 result.json |

## 4. 自检清单（逐条勾选，对应评分维度）

**实际效果**
- [ ] 走通「材料 → 标定 → 组图 → 导出」，不是套模板插画
- [ ] 每个面板的 `μm/px`、通道、颜色、方向与来源一致
- [ ] 图中不出现材料中不存在的基因名/浓度/时间点/单位/倍数
- [ ] 比例尺数值、单位与标定逐项一致，`scale_px × μm/px == label`
- [ ] 图面含面板、比例尺、面板编号、图例/图注等必要元素
- [ ] `provenance`/`evidence_map` 每条可定位到来源，可独立复核

**使用增益**
- [ ] 改 `calibration.json` 重跑 `render` 能重绘，比例尺随标定更新
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] `change_log` 如实记录人工修改量与返工轮次

**创新增益**
- [ ] 文字/元数据 → 标定记录表的抽取方法可说明（`references/scalebar-rules.md` §1）
- [ ] 比例尺由标定表派生（legend 与面板同源），改标定值自动重算
- [ ] `validate` 真实运行，做比例尺诚信量算 + 契约完整性 + 产物可打开性

**可靠体验**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性布局，`render` 两次字节一致）
- [ ] 缺数据/缺字体/缺导出器时如实标注，不编造

**生态贡献**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 标定规则、比例尺规范、导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 5. 降级与诚实标注

- 缺 `μm/px` → 该面板不画比例尺，`calibration_status=missing`，写 `uncertainty`。
- 缺 PNG 解码（隔行扫描/罕见位深）→ 该面板不合成 merge，保留原图并标注降级。
- 缺 SVG 渲染器（rsvg-convert/ImageMagick/Inkscape 均无）→ 保留 SVG，
  `export_files` 记 `failed`+`reason`，`status=partial`，不伪造 PNG/PDF。
- 缺字体 → 用 Arial/Helvetica 通用无衬线族，导出器缺字时 `font_check` 标注。
- 材料缺失/矛盾 → 写 `uncertainty`；不确定的数值不画或标「推测」，绝不编造。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不得冒充完成。
