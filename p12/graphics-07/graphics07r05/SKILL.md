---
name: sci-micro-panel
description: 从荧光显微原始图像与元数据抽取通道/像素尺寸信息，换算真实比例尺，生成分层可编辑的多面板显微组图 SVG 并导出 PNG/PDF；result.json 逐字段对齐 case.json 的 output_contract，每步写 change_log。用于荧光显微组图与比例尺等科研绘图任务；不做定量测量、不替代成像软件、不美化海报。
version: 3.0.0
---

# 荧光显微组图与比例尺（sci-micro-panel）

## 1. 角色与适用场景

负责「显微原图 + 元数据 → 可编辑组图 SVG → 合规导出件」完整链路：发现并识别通道、
从元数据读取像素物理尺寸（µm/px 或 nm/px）、把物理长度换算成图上像素长度绘制比例尺、
按网格布局拼接多面板、逐面板标注字母与通道，并交付可编辑源文件与栅格化导出件。

适用：荧光显微多面板组图、多通道 merge/composite 拼图、比例尺标注、图像面板规范化。

不适用：荧光强度定量测量、共定位分析、图像去噪/反卷积、三维重建、海报美化、论文正文。
判定的成功标准只有三点可检验：① 每个面板、通道、比例尺、数值都能追溯到材料或金标准；
② 比例尺由像素物理尺寸换算而来，绝不凭感觉画一个长度；③ result.json 的字段与
case.json 的 `output_contract` 一一对应，且 change_log 如实记录每步改动。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、输出约束（`output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（显微图像、元数据）由 case.json 指定路径，通常在 `/input/` 下。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补通道名、像素尺寸、比例尺长度或
单位。** 图像格式探测走标准库头解析（PNG/JPEG/TIFF）；元数据优先 JSON，其次 CSV/TSV、
YAML-lite、key:value 文本。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约（本版核心：逐字段对齐 + change_log）

必须产出 `/app/output/result.json`。构建顺序固定：

1. 读取 case.json 的 `output_contract`，**原样保留全部字段名**，不改名、不删除、
   不静默省略；缺值按类型给 `null` / `[]` / `{}` / `""`。
2. 已识别语义字段用真实计算值回填：`case_id`、`status`、`primary_outputs`、
   `editable_source_files`、`export_files`、`sources`、`uncertainty`、`provenance`、
   `evidence_map`、`change_log`、`runtime` 等（别名映射见 `references/contract-checklist.md`）。
3. 未识别字段按声明类型回填缺省值，并在 `degradations` 中如实说明，不冒充已计算。
4. 追加本包强化字段：`pending_human`、`errors`、`degradations`、`evidence_map`、
   `runtime`、`scale_bars`。
5. `change_log` 每步一条：`{time, action, detail}`，记录 scaffold/inspect/render/
   export/finalize 及任何人工修改，时间 ISO8601。

`status` 五态诚实取值：`complete | partial | insufficient_evidence | input_error |
failed`。材料不足给 `insufficient_evidence`；缺渲染器但 SVG 已产出给 `partial`；
任何情况都不伪造 PNG/PDF 或评测分数。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取换算 | 3–7 min | ≤20 | 图像/元数据 → figure_spec.json + evidence_map.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → 校验 |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json |

具体步骤（脚本从 Skill 根目录用相对路径调用，全部标准库）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取与换算**：`python -B scripts/main.py inspect --input /input --out /app/output --work /app/work`。
   发现图像与元数据，写 `/app/work/extraction_report.json`、`figure_spec.json`、
   `evidence_map.json`。随后读实际文本形成可核对清单：通道、像素尺寸、比例尺长度、
   单位、图例项。每条写 locator + 逐字 quote。
3. **生成源文件**：`python -B scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python -B scripts/main.py export --svg /app/output/figure.svg --spec /app/work/figure_spec.json --out /app/output --work /app/work`。
5. **合并收尾**：`python -B scripts/main.py finalize --result /app/output/result.json --spec /app/work/figure_spec.json --case /input/case.json --out /app/output --work /app/work`，
   然后 `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output --case /input/case.json`。
6. 交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

一键跑通：`python -B scripts/main.py pipeline --input /input --case /input/case.json --out /app/output --work /app/work`。

## 5. 比例尺与证据溯源规则

- 比例尺唯一合法来源：`pixel_size`（µm/px 或 nm/px）与图像宽度。图上长度
  `pixels = length / pixel_size`；长度从 1/2/5×10ⁿ 序列选「好看」值，且落在图像宽度
  的 4%–70% 之间。缺像素尺寸时**不画比例尺**，标「比例尺未报告」并写
  `not_reported`，绝不编造。
- `evidence_map` 每条含 `locator`（file/anchor）与 `quote`（逐字原文）；`status` 五态：
  `confirmed / inferred / pending_human / conflict / not_reported`。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据可机器复核。OCR/头解析来源如实标注。
- 冲突不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「原图/元数据 → 组图 SVG → 导出」，不是套模板插画
- [ ] 每个面板、通道、比例尺方向与来源一致（µm≠nm、抑制≠激活、merge 与单通道不混淆）
- [ ] 图中不出现材料中不存在的通道名/像素尺寸/比例尺长度/单位
- [ ] 比例尺长度=像素尺寸换算值，图例配色与通道逐项一致
- [ ] 覆盖面板、通道标注、比例尺、单位、面板字母等必要图面元素
- [ ] provenance/evidence_map 每条能定位到来源，可独立复核

**使用增益（25）**
- [ ] 改数据/通道后能重绘（改 figure_spec.json 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录每步动作与人工修改量

**创新增益（15）**
- [ ] 文字/元数据→通道与像素尺寸清单的抽取方法可说明（§5）
- [ ] 比例尺由 pixel_size 驱动重绘（scale_bars 与 panels 同源）
- [ ] validate 真实运行并检查契约字段与产物头

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库+可选渲染器）、路径、边界与维护信息齐全
- [ ] 通道配色表、比例尺换算、导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

## 7. 降级与诚实标注

- 缺像素尺寸 → 不画比例尺，`not_reported` + uncertainty，不猜长度。
- 缺元数据 → 从文件名推断通道并标 `inferred`；无法推断则标「推测」。
- 缺渲染器（rsvg-convert/inkscape/magick/cairosvg/PIL 均无）→ 保留 SVG，export_files
  记 failed+reason，status=partial，不伪造 PNG/PDF。
- TIFF 无法内嵌/转换 → 引用原文件或占位框并写 uncertainty，说明需成像软件复核。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成。

## 8. 脚本

从 Skill 根目录用相对路径调用，硬依赖仅 Python 标准库（外部渲染器经 subprocess 调用，
PIL/cairosvg 仅作可选栅格化降级）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py inspect --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python -B scripts/main.py export --svg <in.svg> --spec <spec.json> --out <dir> --work <dir>`
- `python -B scripts/main.py finalize --result <result.json> --spec <spec.json> --case <case.json> --out <dir> --work <dir>`
- `python -B scripts/main.py validate --result <result.json> --output-dir <dir> --case <case.json>`
- `python -B scripts/main.py pipeline ...`（一键跑通）
- `python -B scripts/selftest.py`（自检，退出码 0）

## 9. 边界

- 不做定量测量/统计分析，不替代 ImageJ/Fiji 等成像软件。
- 没有真实图像或像素尺寸时，输出「材料不足」而非示例填充。
- 一个 Skill 只解决荧光显微组图这一类任务，不做通用大而全绘图器。
- 交付前在一个不含作者本机依赖的环境重跑 selftest 验证可复现。
