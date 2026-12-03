---
name: fluo-panel-scalebar
description: 从荧光显微图像与案例元数据（像素尺寸、通道）构建带可溯源比例尺的分层可编辑 SVG 组图，并导出 PNG/PDF、产出满足 output_contract 的 result.json。核心强化点是比例尺物理量换算的可复核性：每个 µm/px 与像素长度都带 locator 与逐字 quote，图元与证据通过 data-evidence-id 互指。适用荧光显微组图、多通道拼接、比例尺标定与图表编辑；不用于图像降噪/分割/定量分析或海报美化。
version: 1.0.0
---

# 荧光显微组图与比例尺（fluo-panel-scalebar）

## 1. 角色与适用场景

负责「显微图像 + 案例元数据 → 比例尺标定 → 可编辑组图 → 合规导出件」的完整
链路。本 Skill 解决该题唯一的科学难点：**比例尺必须由像素尺寸换算得到，而不是
手写一个好看的 µm 数字**。每个通道、每个比例尺、每个图例项都要能指回材料的
逐字片段。

判定成功看三点可检验标准：① 每个面板的通道名/颜色/字母与材料一致，比例尺的
`length_um = length_px × pixel_size_um` 自洽可回算；② 交付物含分层可编辑 SVG +
真实导出件 + 满足 output_contract 的 result.json；③ 不出现材料里没有的通道名、
浓度、时间点或单位。

## 2. 输入契约

运行时原始输入固定为 `/input/case.json` 与 `/input/task.md`；材料文件（荧光图像、
PNG/TIFF、元数据表）由 case.json 指定路径，通常在 `/input/` 下。**必须先读实际
文件内容，禁止仅凭文件名脑补通道、颜色、像素尺寸或单位。**

- 先扫描输入目录，不假设固定文件名/键名；case.json 缺失或坏 JSON 也能降级。
- 像素尺寸常见键：`pixel_size_um` / `pixel_size_nm` / `um_per_pixel` /
  `pixels_per_um` / `scale`，或在 `images[0]`、`panels[0]` 内；也读取 PNG `pHYs`
  与 TIFF `OME-XML PhysicalSizeX` / `XResolution`（详见 references/checklist.md）。
- 工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 case.json 的 output_contract 全部
字段**（缺值给 null/[]，不改名不删未知键），并增补本包字段：`case_id`、`status`、
`primary_outputs`、`editable_source_files`、`export_files`、`scale_bars`、`panels`、
`provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、
`degradations`、`change_log`、`runtime`。字段语义与比例尺公式见
`references/checklist.md`。各数组为空时必须在对应字段或 uncertainty 说明原因，
不得静默省略。主产物为分层 SVG（layer-panels / layer-scalebars / layer-legend /
layer-title），图元带 `data-evidence-id` 与 `data-source-ref`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**；任何阶段都不等收尾才写文件。**前 3 分钟内必须
先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取换算 | 3–7 min | ≤20 | 实际材料 → figure_spec.json + evidence_map.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

脚本均从 Skill 根目录用相对路径调用：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
   （读取失败也要先写 partial 骨架）。
2. **抽取与换算**：`python -B scripts/main.py extract --input /input --out /app/output --work /app/work`
   → 写 `/app/work/figure_spec.json`、`evidence_map.json`、`extraction_report.json`；
   读实际材料核对通道、方向、单位，形成清单（见 references/checklist.md §1–2）。
3. **生成源文件**：`python -B scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python -B scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python -B scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --work /app/work`
   → 逐条过 §5 清单，修复比例尺/图例不一致，补 limits，置 status。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料 → 图元规格 → 分层 SVG → 导出件」，不是套模板插画
- [ ] 每个面板的通道名、颜色、字母标签与材料一致，抑制/激活等方向性语义不倒置
- [ ] 比例尺 length_um / length_px / pixel_size_um 三者自洽，可回算验证
- [ ] 图中不出现材料里不存在的通道名 / 浓度 / 时间点 / 单位
- [ ] 图例项、配色与面板通道逐项一致
- [ ] evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 改 spec 重跑 render 能重绘；SVG 分层可编辑，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 比例尺 nice_ceil 换算方法可说明（references/checklist.md §2）
- [ ] 通道颜色由名称规则映射，图例与面板同源（channel_color）
- [ ] validate 真实运行且退出码 0

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图；重复运行产出稳定
- [ ] 缺数据 / 缺渲染器 / 坏 JSON 时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界齐全；默认配色 / 比例尺规整 / SVG 分层模板可复用
- [ ] selftest.py 沉淀可分享经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 降级策略（诚实标注 limitations，不编造）

- 缺 case.json / 坏 JSON → status=partial，case_id=unknown，uncertainty 说明，继续处理其余材料。
- 缺 pixel_size_um 且图像无元数据 → 比例尺不画，写 pending_human + uncertainty，不填假数值。
- TIFF 像素无法解码 → 保留元数据抽取与换算，SVG 标「图像未嵌入」，sources 记需转换。
- 无 rsvg-convert / inkscape / cairosvg → export_files 记 failed+reason，保留 SVG，status=partial。
- 缺字体 → 用 sans-serif，导出 font_check="rasterized"；无法嵌入写 uncertainty。
- 材料矛盾 → 两来源都记录并标 conflict；不确定项不画或标「推测」，绝不编造。

所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成。
