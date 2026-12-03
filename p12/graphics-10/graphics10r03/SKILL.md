---
name: sci-graphics-verifier
description: 从科研材料（文字、数据表、草图）抽取实体/关系/数据映射，生成分层可编辑 SVG，并完成规范导出（PNG/PDF）与逐项文件检查；核心是确定性：同输入两次运行产物字节一致，内置自检脚本与可勾选清单。适用于机制图、流程图、结构关系图与图表编辑；不用于统计数值计算、海报美化或论文正文写作。
version: 3.0.0
---

# 科研绘图·规范导出与文件检查（sci-graphics-verifier）

## 1. 角色与适用场景

负责「来源材料 → 可编辑图稿 → 合规导出件 → 文件检查报告」的完整链路：抽取科学
实体与关系，按图形语法确定性布局，导出 SVG/PNG/PDF，并逐项核对尺寸、DPI、色彩
空间、字体与产物可打开性。成功只看三点可检验标准：① 每个实体、关系、数值、单位
都能追溯到材料（locator + 逐字 quote）；② 图例、配色、坐标与数据逐项一致，改数据
后重绘；③ 同一输入两次运行，SVG/PNG/PDF 与 result.json 的科学内容字节级一致。

不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画美化、论文正文与文献
综述。判定成功不看美观，只看可溯源、可复现、可复核。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`、版式规则。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（论文 PDF、数据表、草图）由 case.json 指定路径或散落在 `/input/` 下。
**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补实体、基因名、浓度、时间点
或单位。** PDF 无文本层时用 pdftotext 失败即标注「需 OCR」，不臆造。工作目录
`/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：先回填 case.json 中 `output_contract` 的
**全部字段**（缺值填 `null`/`[]`/`{}`，不改名、不删未知键），再增补以下字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized", "tool": "builtin-png",
     "note": ""}
  ],
  "provenance": [
    {"element": "n1", "kind": "entity", "evidence_id": "ev_001",
     "source_ref": "paper.pdf", "mapping": "node label=...", "version": "v1",
     "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "entity", "claim": "...", "source_ref": "paper.pdf",
     "locator": {"page": 3, "anchor": "para 2"}, "quote": "逐字原文",
     "status": "confirmed", "basis": "text", "maps_to": ["n1"], "notes": ""}
  ],
  "sources": [{"ref": "paper.pdf", "path": "/input/paper.pdf", "locator": "p3",
               "used_for": "机制关系"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [{"item": "", "reason": ""}],
  "errors": [], "degradations": [],
  "file_checks": {"svg": {"ok": true}, "png": {"ok": true}, "pdf": {"ok": true},
                  "dimension_consistency": {"ok": true}, "contract": {"ok": true},
                  "determinism": {"ok": true}},
  "change_log": [{"seq": 0, "time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "finished_at": "ISO8601", "case_keys": [],
              "contract_required": [], "build_fingerprint": "", "deterministic": true}
}
```

字段语义与图面语法见 `references/figure-grammar.md`，自检清单见
`references/self-check-checklist.md`。各数组为空时必须在对应字段或
`uncertainty` 中说明原因，不得静默省略。**确定性契约**：仅
`runtime.started_at`、`runtime.finished_at`、`change_log[].time` 三个字段携带
墙钟时间，其余内容由输入唯一确定并由 `runtime.build_fingerprint` 锁定。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → SVG → PNG/PDF → check |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json |

脚本均从 Skill 根目录用**相对路径**调用，只依赖 Python 标准库：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial` 骨架；空输入写 `insufficient_evidence` 语义到 uncertainty。
2. **抽取**：`python scripts/main.py extract --input /input --out /app/output --work /app/work`，
   写 `/app/work/extraction_report.json`。随后读实际文本，形成实体/关系（激活/抑制/
   包含/并列/上下游/因果/时序/映射）、数值与单位、图例项清单，写
   `/app/work/evidence_map.json`（locator + 逐字 quote）与
   `/app/work/figure_spec.json`。
3. **成图**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --spec /app/work/figure_spec.json --out /app/output --work /app/work`；
   再 `python scripts/main.py check --result /app/output/result.json --output-dir /app/output --spec /app/work/figure_spec.json --work /app/work`。
5. **合并收尾**：`python scripts/main.py finalize --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --work /app/work`，
   逐条过自检清单，修复实体/方向/图例不一致，置 status 与 build_fingerprint。

## 5. 证据溯源与确定性

- `evidence_map` 每条必须含 `locator` 与逐字 `quote`；缺任一者，`check` 直接报错。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`，图元与证据可机器复核；`basis="ocr"` 时 sources 标「OCR，需人工复核」。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。
- **确定性**：内置渲染无随机数、无墙钟时间；所有 JSON 用 canonical 序列化；所有遍历先排序。
  同输入两次运行产物字节一致（详见 `references/self-check-checklist.md`）。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**：走通材料→图稿→导出；每个实体/关系/方向/层级与来源一致；图中不
出现材料中不存在的基因名/浓度/时间点/单位；图例项/配色/标记与数据逐项一致；覆盖必要
图面元素；provenance/evidence_map 每条可定位复核。

**使用增益（25）**：改 spec 重跑可重绘；输出可编辑 SVG；change_log 如实记录返工轮次。

**创新增益（15）**：文字→实体关系清单抽取方法可说明；legend 与 elements 同源驱动重绘；
导出前合规检查真实运行（file_checks 不空转）。

**可靠体验（10）**：按本文件可独立出图；重复运行稳定、异常可识别；缺数据/缺字体/导出失败
如实标注不编造。

**生态贡献（10）**：说明/依赖/路径/边界齐全；模板/配色/图例规范/导出预设可复用；沉淀经验
不预写答案。

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → pdftotext 失败即标注「需 OCR」，不臆造内容。
- 缺字体 → 内置 PDF 用标准 Helvetica（非嵌入），`font_check` 如实写；无法嵌入不伪造。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 failed+reason，status=partial。
- 缺外部渲染器 → 降级到内置确定性 SVG/PNG/PDF；PNG 非 ASCII 字符以占位/近似字形呈现并标注。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用（全部只用 Python 标准库，外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --spec <spec.json> --out <dir> --work <dir> [--engine auto|builtin|external]`
- `python scripts/main.py check --result <result.json> --output-dir <dir> --spec <spec.json> --work <dir>`
- `python scripts/main.py finalize --result <result.json> --evidence <evidence_map.json> --spec <spec.json> --work <dir>`
- `python -B scripts/selftest.py`

`--input/--out/--work` 缺省分别为 `/input`、`/app/output`、`/app/work`。
