---
name: curve-digitizer
description: 从科研曲线图片（PNG/JPEG/PDF）恢复坐标轴标定与数据点，产出可溯源、可编辑、可重绘的分层 SVG，并导出 PNG/PDF。核心强化点是「像素证据溯源 + 纯标准库兜底」：每条结论带像素 locator 与逐字 quote，无 Pillow/OpenCV/渲染器时仍能读图并导出真实 PNG。适用于折线/散点/单值或多值曲线的数据提取与重绘；不用于统计建模、海报美化或论文正文写作。
version: 2.0.0
---

# 曲线图片的数据恢复与可编辑重绘（curve-digitizer）

## 1. 角色与适用场景

完成「曲线图片 → 数据点 → 可编辑重绘 → 导出件」的完整链路：读入曲线图，检测
坐标轴框架与刻度，拟合像素↔数据坐标变换，按颜色提取曲线像素并采样为数据点，渲染
分层可编辑 SVG，并导出 PNG/PDF。适用：折线图、散点图、单值曲线与可分段的多值曲线的
数字化、重绘与再排版。

不适用：统计建模与方法选择、海报/封面版式、艺术插画美化、论文正文与文献综述。
成功不看美观，只看三点可检验标准：① 每个恢复的数值、曲线、标定锚点都能指回像素
证据（locator + 逐字 quote）；② 数据坐标与像素坐标的换算可复核，改数据后可重绘；
③ 交付物同时含可编辑源文件、数据文件与合规导出件。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（若存在）。
- `/input/task.md`：题目总体要求与评分维度。

材料（曲线图 PNG/JPEG/BMP/PDF 等）由 case.json 指定路径，通常在 `/input/` 下。
**必须先读实际文件，禁止仅凭文件名或领域标签脑补坐标范围、单位、曲线数量或颜色。**
脚本会自行发现材料并解码；PDF/JPEG 无直接解码能力时经 subprocess 调用 pdftoppm/
ImageMagick 转 PNG，并在 sources 中如实标注所用工具。工作目录 `/app/work/`，最终产物
写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`。先原样回填 case.json `output_contract` 的全部键
（缺值给 `null`/`[]`，不改名、不删未知键），再增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
     "tool": "stdlib-png-writer", "status": "ok", "note": ""}
  ],
  "data_files": [{"path": "points_s0.csv", "kind": "csv", "points": 0, "columns": ["x", "y"]}],
  "provenance": [{"element": "s0", "kind": "curve", "evidence_id": "ev_s0",
                  "source_ref": "fig.png", "mapping": "...", "version": "v1",
                  "confirmed": true}],
  "evidence_map": [{"id": "ev_s0", "claim_kind": "curve", "claim": "...",
                    "source_ref": "fig.png",
                    "locator": {"kind": "pixel_region", "frame": {}, "color": "#.."},
                    "quote": "pixel trace color=... n=...", "status": "confirmed",
                    "basis": "pixel", "maps_to": ["s0"], "notes": ""}],
  "sources": [{"ref": "fig.png", "path": "/input/fig.png", "locator": "pixel",
               "used_for": "曲线数据恢复"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "ended_at": null, "case_keys": []}
}
```

字段语义与逐条规则见 `references/contract-checklist.md` 与
`references/digitize-protocol.md`。各数组为空时必须在对应字段或 `uncertainty` 中说明
原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 标定 | 3–7 min | ≤20 | 曲线图 → analysis.json + calibration.json + evidence 增量 |
| 2 提取重绘 | 7–12 min | ≤20 | calibration → figure_spec.json → SVG → PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架，把缺口写入 uncertainty。
2. **发现与检测**：`python scripts/main.py discover ...` 解码图片，检测坐标轴框架、
   刻度像素位置、候选曲线颜色，写 `/app/work/analysis.json`。Agent 读该清单与实际图，
   填写刻度数值与曲线确认信息到 `/app/work/calibration_input.json` 与
   `/app/work/trace_input.json`。
3. **拟合标定**：`python scripts/main.py calibrate --analysis ... --cal ... --out /app/work/calibration.json`。
   线性/对数轴均按锚点最小二乘拟合，写像素↔数据变换。
4. **提取曲线**：`python scripts/main.py trace ...` 按颜色提取像素、单值列采样、
   换算数据坐标，写 `points_<id>.json/csv`、`evidence_map.json`、`figure_spec.json`。
5. **渲染重绘**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
6. **导出**：`python scripts/main.py export --svg ... --spec ... --out /app/output`。
   PNG 由纯标准库栅格化兜底，PDF 尝试 rsvg-convert/inkscape/cairosvg。
7. **合并复核**：`python scripts/main.py merge ...` 合并 evidence/provenance，逐条过
   §6 清单，置 status；最后 `python scripts/main.py validate ...`（退出码 0 为通过）。

## 5. 证据溯源规范（本包侧重点）

每个关键结论/数值/图元都必须能指回材料：

- `evidence_map` 每条必须含 `locator`（结构化定位：`pixel_region` 的 frame/color/n、
  或刻度 `tick` 的 axis/index/pixel）与 `quote`（逐字 OCR 文本或像素统计串）；缺任一者，
  validate 直接报错。
- `status` 五态：`confirmed`（像素证据支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、`not_reported`（材料
  未记载，用于显式负向核验「无单位/无该曲线/无刻度」）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据可机器复核；OCR 或外部转换得到的数值标「需人工复核」。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「图片→标定→数据→重绘→导出」，不是套模板插画
- [ ] 每个实体、关系、方向、层级与来源一致（曲线颜色/数量/标签不倒置、坐标轴范围不颠倒）
- [ ] 恢复数据与像素逐列一致，抽样回代误差可控（自测 <2%）
- [ ] 图中不出现材料中不存在的标签/单位/曲线/数值
- [ ] 覆盖坐标轴、刻度、图例、标注、单位、曲线等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到像素/OCR 来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 figure_spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签/颜色不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 图片→数据点抽取方法可说明（§5 与 references/digitize-protocol.md）
- [ ] 图例与 series 同源（数据驱动 legend）
- [ ] 导出前合规检查（validate）真实运行，且有无渲染器都能出 PNG

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺字体/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 标定/采样/渲染/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺文本层/无刻度 → 无法标定就不出图，置 status=`partial` 并在 uncertainty 记 insufficient_evidence，不猜轴范围。
- JPEG/PDF 无解码器 → 用 subprocess 转 PNG 并记录工具；仍失败则 `failed`，保留原图引用。
- 缺渲染器 → 纯标准库栅格化出 PNG（`font_check=rasterized`）；PDF 记 `failed+reason`，不伪造。
- 图片模糊/曲线重叠 → 采样点标 `inferred` 或 `pending_human`，不编造数值。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 目录与脚本

```text
curve-digitizer/
├── SKILL.md                # 本文件
├── scripts/
│   ├── main.py             # CLI 调度（scaffold/discover/calibrate/trace/render/export/validate/merge）
│   ├── core.py             # 实现：PNG 编解码、框架/刻度/颜色检测、标定、采样、渲染、导出
│   └── selftest.py         # 端到端自检（合成曲线图跑全链路）
└── references/
    ├── digitize-protocol.md # 标定与采样协议、精度与误差处理
    └── contract-checklist.md # 输出契约字段语义与逐条核对清单
```

所有脚本仅依赖 Python 标准库；外部渲染器经 subprocess 调用，找不到就降级。运行示例：

```bash
python scripts/main.py --help
python scripts/main.py scaffold --input /input --out /app/output --work /app/work
```

## 9. 边界

一个 Skill 只解决「曲线图片数据恢复与可编辑重绘」一类任务；不做通用大而全绘图工具。
没有真实材料时输出「材料不足」而不是示例填充；不确定的数值标推测或待人工，不编造。
