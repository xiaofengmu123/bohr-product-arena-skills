---
name: sci-curve-recovery
description: 从科研曲线图片（PNG/PDF）恢复数据点、标定坐标轴并重绘为可溯源的可编辑 SVG/PNG/PDF。证据溯源强化：每条轴标定、曲线追踪与图例结论都带像素级 locator 与逐字 quote，evidence_map 按 axis_calibration / curve_trace / legend_text / color_sample 细分，并记录 basis（vision/pixel/ocr/text）。适用于线图、散点图与图表的数据数字化与可编辑重绘；不用于统计拟合检验、海报美化或论文正文写作。
version: 2.0.0
---

# 曲线图片数据恢复与可编辑重绘（sci-curve-recovery）

## 1. 角色与适用场景

负责「曲线图片 → 数据点 → 可编辑图稿 → 合规导出件」的完整链路：解码栅格图像、
检测轴框与刻度、逐列追踪各条曲线、按轴标定映射到数据坐标，产出可编辑 SVG、
逐曲线 CSV、`recovered_data.json`，并自绘 PNG 与极简矢量 PDF。判定成功只看三点
可检验标准：① 每个数据点、轴范围、单位都能追溯到来源图像的具体像素区域或逐字
读图文本；② 改 `figure_spec.json` 或 `recovered_data.json` 后可重跑重绘，图例/坐标
与数据同源一致；③ 交付物同时含可编辑源文件与可打开导出件。

不适用：统计模型选择与拟合优度检验、海报封面版式、艺术插画美化、论文正文写作。
数据恢复本身不做曲线平滑/外推，仅忠实转写像素可见内容，并如实标注误差来源。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料图像（PNG/PDF 曲线图）由 case.json 指定路径，通常在 `/input/` 下。**必须先
读实际文件内容，禁止仅凭文件名或领域标签脑补曲线条数、轴范围、单位、颜色或图例。**
PNG 由本包标准库解码；PDF 经 `pdftoppm` 转 PNG；无文本层/OCR 需求时，轴刻度数值
与图例文本由 Agent 读图录入并标 `basis="vision"`。工作目录 `/app/work/`，最终产物写
`/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：先原样回填 case.json 中 `output_contract` 的全部
键（缺值给 `null`/`[]`，不改名、不删未知键），再补齐本包标准字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"},
                       {"path": "recovered_data.json", "kind": "json"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "editable": true, "bytes": 0},
    {"path": "data_c1.csv", "kind": "csv", "editable": true, "bytes": 0}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 800, "height_px": 600,
     "dpi": 96, "color_space": "RGB", "tool": "stdlib-png"},
    {"path": "figure.pdf", "format": "pdf", "tool": "stdlib-pdf"}
  ],
  "recovered_data": [{"id": "c1", "label": "", "color": [200,40,40],
                      "path": "data_c1.csv", "n": 0, "x": [], "y": []}],
  "provenance": [{"element": "c1", "kind": "curve", "evidence_id": "ev_003",
                  "source_ref": "figure.png", "mapping": "pixel->data",
                  "version": "v1", "confirmed": true}],
  "evidence_map": [
    {"id": "ev_003", "claim_kind": "curve_trace", "claim": "…",
     "source_ref": "figure.png",
     "locator": {"image": "figure.png", "kind": "curve", "axis": null,
                 "region": {"x0": 0, "y0": 0, "x1": 0, "y1": 0},
                 "color": [200, 40, 40]},
     "quote": "逐列取颜色 #c82828 像素的中位 y（5 点中值平滑）",
     "status": "inferred", "basis": "pixel", "maps_to": ["c1"], "notes": ""}
  ],
  "sources": [{"ref": "figure.png", "path": "/input/figure.png", "used_for": "曲线追踪"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面语法见 `references/curve-grammar.md` 与 `references/contract-checklist.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。**前 3 分钟
内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) |
| 1 抽取标定 | 3–8 min | ≤24 | 实际图像 → ingest_report + figure_spec + evidence |
| 2 追踪成图导出 | 8–12 min | ≤20 | figure_spec → recovered_data/CSV → SVG/PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤12 | 产物自检 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读不到输入也要先写 `status=partial/failed` 骨架，并把原因写进 uncertainty/degradations。
2. **解码与检测**：`python scripts/main.py ingest …` 解码图像，检测轴框/刻度/主色，
   写 `/app/work/ingest_report.json`。Agent 读图核对轴范围、单位、曲线颜色与图例文本。
3. **写标定规格**：把 `figure_spec.json`（plot_box、axes.min/max/scale、curves、
   legend）写入 `/app/work/`；每条标定都记 evidence（locator + 逐字 quote）。
4. **追踪**：`python scripts/main.py trace --spec /app/work/figure_spec.json …` 产出
   `/app/output/recovered_data.json` 与逐曲线 CSV。
5. **成图导出**：`python scripts/main.py render …` 生成 `figure.svg`；再 `python
   scripts/main.py export …` 生成 `figure.png` 与 `figure.pdf`（标准库自绘，无外部渲染器）。
6. **合并收尾**：`python scripts/main.py merge …` 合并 evidence/provenance/产物清单，
   逐条过 §6 清单，修复轴/图例/曲线不一致，补 uncertainty，置 status；最后
   `python scripts/main.py validate …`。

## 5. 证据溯源规范（本包侧重点）

每个关键结论、数值、曲线图元都必须能指回来源图像的具体像素区域或逐字读图文本：

- `evidence_map` 每条必须含 `locator` 与 `quote`，缺任一者 validate 直接报错。
  `locator` 是结构化对象：`{"image","kind","axis","region","color"}`；`region` 给像素
  包围盒，曲线类证据额外给 `color` 精确到 RGB。
- `claim_kind` 细分：`axis_calibration`、`curve_trace`、`legend_text`、`color_sample`、
  `unit_reading`、`marker_style`；`basis` 细分 `vision|pixel|ocr|text`，如实标注结论来源。
- `quote` 对文本证据（轴刻度、图例、单位）必须是逐字原文；对像素证据写精确的可复现
  操作式，如「逐列取颜色 #c82828 像素的中位 y（5 点中值平滑）」。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`、`conflict`（两来源不一致，都记录）、`not_reported`（图像未记载）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据可机器复核。冲突不隐藏；不虚构引用、DOI、数值、单位；缺失写
  pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「图像→数据→图稿→导出」，不是套模板插画
- [ ] 每条曲线、轴范围、单位、图例与来源一致（抑制/衰减方向不倒置、对数轴不误当线性）
- [ ] 图中不出现图像中不存在的曲线条数/轴范围/单位/图例文本
- [ ] 图例项、配色、刻度、坐标与 recovered_data.json 逐项一致，改数据可重绘
- [ ] 覆盖轴框、刻度、标签、单位、图例、曲线、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到像素区域或逐字读图文本，可独立复核

**使用增益（25）**
- [ ] 改 `figure_spec.json`/`recovered_data.json` 后重跑 render/export 能重绘
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 像素逐列中值追踪 + 标定映射的方法可说明（§5）
- [ ] 数据表驱动图例重绘（legend 与 recovered_data 同源）
- [ ] validate 真实运行并校验 locator/quote/产物格式

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次数据恢复与出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/解码失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] PNG 解码/编码、轴检测、SVG/PNG/PDF 渲染模块可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 输入非 PNG/PDF（JPEG/TIFF/交错 PNG）→ 记 degradation 并给可操作提示，不假装已解码。
- PDF 缺 `pdftoppm` → 保留原始材料，`export_files`/`status` 如实降级，不伪造 PNG/PDF。
- 无 OCR → 轴刻度与图例由 Agent 读图，`basis="vision"`，不确定处写 uncertainty。
- 图像多值曲线（闭合环/回折）→ 逐列取中值会欠采样，写 uncertainty 并保留原始采样。
- 缺字体 → PNG 用内置 5x7 点阵字，非 ASCII 字形降级为近似或 `?`，SVG 保留全量文本。
- 材料缺失或矛盾 → 写 uncertainty/conflict；不确定的曲线不画或标「推测」，绝不编造
  曲线、轴范围、单位或图例。所有 limitations 写入 uncertainty 与 change_log，不在
  result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（PDF 栅格化经 subprocess 调 pdftoppm）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py ingest --input /input --out /app/output --work /app/work`
- `python scripts/main.py trace --spec <spec.json> --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --data <recovered_data.json> --svg <out.svg>`
- `python scripts/main.py export --spec <spec.json> --data <recovered_data.json> --out <dir> --work <dir>`
- `python scripts/main.py merge --result <result.json> --evidence <evidence_map.json> --spec <spec.json> --data <recovered_data.json> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python -B scripts/selftest.py`
