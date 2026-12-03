---
name: curve-digitizer
description: 从科研曲线图（位图/PDF）恢复曲线数据点（数字化），经「提取计划 plan.json → 结构图模型 figure_model.json」两级中间表示，生成可溯源、可编辑、可重绘的分层 SVG 与 CSV/JSON 数据文件，并导出 PNG/PDF、执行标定残差与输出契约自检。适用：曲线图数据恢复、可编辑重绘、图数据抽取与复核；不用于统计拟合、海报美化或论文正文写作。
version: 2.0.0
---

# 曲线图数据恢复与可编辑重绘（curve-digitizer）

## 1. 角色与适用场景

负责「曲线图片 → 数据点 → 可编辑重绘 → 合规导出」的完整链路。核心不是画一张
好看的图，而是把图中的曲线**逐点恢复为可复核的数据**，并输出可编辑、可重绘的
源文件。判定成功看三条可检验标准：① 每个数据点、标定锚点、图例项都能指回图中
像素位置或材料逐字片段；② 数据坐标与像素锚点经双向映射校验一致（残差已量化）；
③ 交付物同时含数据文件、可编辑 SVG 源文件与导出件，且改数据后可确定性重绘。

不适用：统计拟合/方法选择、海报封面版式、艺术插画美化、论文正文与文献综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（曲线图 PNG/JPEG、PDF、辅助数据表）由 case.json 指定路径，通常在
`/input/` 下。**必须先读实际文件，禁止仅凭文件名或领域标签脑补基因名、浓度、
时间点、单位。** PDF 无文本层时用 `pdftoppm` 栅格化，并如实标注识别来源。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，含题目 `output_contract` 的全部字段（缺值
`null`/`[]`，不改名不删未知键），并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1200, "height_px": 900,
     "tool": "rsvg-convert", "status": "ok", "reason": ""}
  ],
  "data_files": [
    {"path": "curves.csv", "kind": "csv"},
    {"path": "curves.json", "kind": "json"}
  ],
  "intermediate_artifacts": [
    {"path": "plan.json", "kind": "extraction-plan"},
    {"path": "figure_model.json", "kind": "figure-model"}
  ],
  "provenance": [
    {"element": "curve-c1-pt0", "kind": "point", "evidence_id": "ev_c1_001",
     "source_ref": "figure.png", "mapping": "x=0 y=0.02 pixel=(140,812)",
     "version": "v1", "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_c1_001", "claim_kind": "point", "claim": "...",
     "source_ref": "figure.png", "locator": {"pixel": [140, 812]},
     "quote": "图中该处曲线读值 x=0,y=0.02", "status": "confirmed", "basis": "image",
     "maps_to": ["curve-c1-pt0"]}
  ],
  "sources": [{"path": "/input/figure.png", "locator": "整图", "used_for": "曲线数字化与标定"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []},
  "digitization": {"n_curves": 1, "n_points": 40, "axis_residuals": []}
}
```

字段语义与中间表示 schema 见 `references/figure-model.md`，契约与清单见
`references/contract-checklist.md`。各数组为空时必须在对应字段或 `uncertainty`
中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；**前 3 分钟内必须先落盘一版
`result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 标定抽取 | 3–7 min | ≤20 | 实际图像 → plan.json + evidence_map.json + 标定锚点 |
| 2 逐点建模 | 7–12 min | ≤20 | 图像读数 → figure_model.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 残差复核 → 修复 → 终版 result.json(status) |

具体步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold`。读取失败也要先写 partial 骨架。
2. **发现材料**：`python scripts/main.py extract`，读图像宽高与格式，写
   `extraction_report.json` 与 `plan.json` 骨架。
3. **写提取计划**：读实际图像，填 `plan.json`（轴标定计划、曲线/图例清单），
   写 `/app/work/evidence_map.json`（locator + 逐字 quote）。
4. **初始化图模型**：`python scripts/main.py model --init`，再由 plan 逐点填
   `figure_model.json`（标定锚点 + 数据坐标 + 像素锚点）。
5. **生成源文件**：`python scripts/main.py render --model <model> --svg /app/output/figure.svg`。
6. **导出与自检**：`python scripts/main.py export --svg ...`；再
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
7. **合并收尾**：`python scripts/main.py merge --result ... --model ... --plan ...`，
   写数据文件、复制中间产物到输出、逐条过自检清单，修复残差/图例不一致，置 status。

## 5. 证据溯源与残差复核（本包侧重点）

- `evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文或
  像素读值描述）；缺任一者 validate 直接报错。
- `status` 五态：`confirmed` / `inferred`（notes 写推理）/ `pending_human` /
  `conflict`（两来源不一致都记录）/ `not_reported`（显式负向核验）。
- 每个图元带 `data-evidence-id` / `data-source-ref` / `data-pixel-*`，
  图元与证据可机器复核。
- `digitization.axis_residuals` 量化「数据坐标 ↔ 像素锚点」双向校验的偏差，
  残差 >6px 必须在 uncertainty 说明原因。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**：走通「图→数据→重绘」；每轴 ≥2 标定锚点且方向正确；每条
曲线 ≥2 点且每点有数据坐标与像素锚点；不出现材料中不存在的名称/单位；图例与
曲线同源对应；轴标题/单位/刻度齐全；残差已量化。

**使用增益（25）**：改 figure_model.json 重跑 render 确定性重绘；SVG 分层可编辑
文本；curves.csv/json 与模型同源；change_log 如实记录返工轮次。

**创新增益（15）**：plan.json 先于逐点落盘；figure_model.json 为单一事实源；
图元与证据互指可机器复核；残差复核真实运行。

**可靠体验（10）**：按本文可独立出图；重复运行稳定；空输入/坏 JSON/缺软件如实
标注不编造。

**生态贡献（10）**：说明、依赖、边界齐全；中间表示 schema 与导出预设可复用；
不预写正式答案。

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 case.json/task.md → status=partial、case_id=unknown，uncertainty 说明。
- 坏 JSON/坏编码 → 记录 errors/degradations，继续处理其余材料。
- 缺 PDF 文本层 → pdftoppm 栅格化，sources 标「栅格化，需人工复核」。
- 缺渲染器 → 保留 SVG，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 材料矛盾/缺失 → 写 uncertainty 或 pending_human；不确定的点标
  `data_origin="derived"`，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py model [--init] --plan <plan.json> --model <model.json>`
- `python scripts/main.py render --model <model.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> [--model <model.json>] --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --model <model.json> --plan <plan.json>`
- `python -B scripts/selftest.py`

维护信息见 `references/figure-model.md` 与 `references/contract-checklist.md`。
