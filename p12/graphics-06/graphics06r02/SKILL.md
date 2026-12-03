---
name: battery-cycle-plotter
description: 面向电池充放电与循环性能作图的可复用 Skill。从 /input/case.json 与数据表（CSV/TSV/JSON/xlsx）抽取圈次、电压、容量、比容量、库仑效率、倍率等列，生成可溯源、可编辑的分层 SVG 图稿并导出 PNG/PDF，最后按 case 的 output_contract 写 /app/output/result.json。本版核心强化点是时间预算与早落盘：900 秒/64 请求按阶段预算执行，前 3 分钟先落盘 partial 骨架，之后每阶段增量更新 result.json 并持久化 checkpoint，断点可续跑。适用于充放电曲线、循环性能（双 Y 轴容量+CE）、倍率性能图；不用于统计建模、海报美化、机制示意图或论文正文写作。
version: 1.0.0
---

# 电池充放电与循环性能作图（battery-cycle-plotter）

## 1. 角色与何时使用

负责「电池数据表 → 可编辑图稿 → 合规导出件」全链路：解析表格，识别列语义，按
三种图族（充放电曲线 / 循环性能 / 倍率性能）组织坐标与图例，渲染分层 SVG，导出
PNG/PDF，并写满足输出契约的 result.json。

成功只看三点可检验标准：① 图中每个序列、数值、单位都能指回源表列；② 图例、
配色、轴与所依据数据逐项一致，改数据可重绘；③ 交付物同时含可编辑源文件与合规
导出件，result.json 字段齐全且诚实。

不适用：统计数值建模、海报版式、艺术美化、机制/结构示意图、论文正文与文献综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

数据文件（CSV/TSV/JSON/xlsx）由 case.json 指定或散落在 `/input/` 下，由
`extract` 自动发现。**必须先读实际文件内容，禁止凭文件名或领域标签脑补圈次、
电压、容量、浓度、倍率或单位。** 工作目录 `/app/work/`，最终产物写 `/app/output/`
（含 result.json）。列语义识别是启发式，必须由 agent 对照数据预览确认后填入。

## 3. 输出契约

必须产出 `/app/output/result.json`，**原样回填 case.json 中 `output_contract` 声明的
全部键**（缺值给 `[]`/`null`，不改名、不删未知键），并至少包含：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg",
                              "layers": true, "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600,
                     "height_px": 1000, "dpi": 300, "color_space": "RGB",
                     "font_check": "rasterized", "tool": "rsvg-convert",
                     "status": "ok|failed", "reason": ""}],
  "provenance": [{"element": "series-<id>", "kind": "series",
                   "evidence_id": "ev_001", "source_ref": "cycle.csv",
                   "mapping": "y=... -> x=...", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "series", "claim": "...",
                     "source_ref": "cycle.csv", "locator": "cycle.csv#col vs col (n=..)",
                     "quote": "逐字原文/原始值", "status": "confirmed",
                     "basis": "table", "maps_to": ["series-<id>"], "notes": ""}],
  "sources": [{"ref": "cycle.csv", "path": "/input/cycle.csv",
               "locator": "columns:...", "used_for": "cycle_performance"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "finished_at": null,
              "case_keys": [], "budget": {"seconds": 900, "requests": 64}}
}
```

字段语义见 `references/plot-spec.md`；自检清单见 `references/checklist.md`。
各数组为空时必须在对应字段或 `uncertainty` 说明原因，不得静默省略。

## 4. 执行流程与时间预算（本版侧重点）

总预算 **900 秒、64 次模型请求**。分五阶段；**前 3 分钟内必须先落盘一版
`result.json`（status=partial），之后每阶段只做增量改进**，任何中途失败都留下合法
产物。`/app/work/state.json` 持久化 checkpoint（阶段状态、requests_used、
elapsed_seconds），支持断点续跑与预算看护。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 落骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + state.json |
| 1 抽取 | 3–7 min | ≤16 | 数据表 → extraction_report.json + plot_spec.json 草案 |
| 2 确认成图 | 7–11 min | ≤18 | 核数据/填 series → figure.svg（可多次 render） |
| 3 导出自检 | 11–13 min | ≤10 | SVG → PNG/PDF → validate |
| 4 收尾 | 13–15 min | ≤12 | merge + 清单复核 → 终版 result.json |

脚本均从 Skill 根目录用相对路径调用（缺省指向 /input、/app/output、/app/work）：

1. **落骨架**：`python -B scripts/main.py scaffold`。读失败也要先写 partial/failed 骨架。
2. **抽取**：`python -B scripts/main.py extract` 写 `/app/work/extraction_report.json` 与
   `/app/work/plot_spec.json` 草案；`python -B scripts/main.py data --file <f> --limit 500`
   核验原始数据。逐列确认语义与单位，填充 series（每条带 source 列映射）。
3. **成图**：`python -B scripts/main.py render --spec /app/work/plot_spec.json --svg /app/output/figure.svg`。
4. **导出**：`python -B scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`。
5. **合并**：`python -B scripts/main.py merge --result /app/output/result.json --spec /app/work/plot_spec.json --work /app/work`，
   自动生成 evidence_map/provenance/sources 并写回 result.json。
6. **自检**：`python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`，
   逐条过 `references/checklist.md`，修复不一致，置 status，补 runtime.finished_at。
7. **预算看护**：`python -B scripts/main.py budget --work /app/work` 看剩余预算；
   `python -B scripts/main.py checkpoint --stage <name> --requests <n>` 记录进度。
   接近上限立即收尾，把未完成项写入 uncertainty/pending_human，不冒充完成。

## 5. 证据溯源规范

- `evidence_map` 每条必须含 `locator`（file#列 vs 列 + n）与 `quote`（表头 + 原始值），
  缺任一者 validate 报错；编号与 SVG 的 `data-evidence-id` 按序列顺序一一对应。
- `status` 五态：`confirmed`（值支持 claim）、`inferred`（列语义自动识别，notes 写推理）、
  `pending_human`、`conflict`（两来源不一致都记录）、`not_reported`（材料未记载，显式负向核验）。
- 渲染器把 `data-evidence-id`/`data-source-ref` 写入每个序列 `<g>`，图元与证据可机器复核。
- 冲突不隐藏；不虚构数值、单位、DOI；缺失写 pending_human 或 not_reported。

## 6. 降级与诚实标注

- 缺列/缺数据 → `uncertainty` 说明，不脑补数值与单位；不确定的序列不画或标「推测」。
- 缺光栅化工具 → 保留 SVG 源文件，`export_files` 记 `failed`+reason，status=partial，不伪造 PNG/PDF。
- 列语义识别是启发式 → sources/provenance 标「需人工确认」，非人工确认的序列 `confirmed=false`。
- 坏 JSON/坏编码/超限文件 → 记录到 errors/degradations，继续处理其余材料。
- 空输入目录 → 退出码 0，写 `insufficient_evidence`，不抛异常。
- 所有 limitations 写入 uncertainty 与 change_log，不冒充完成；不伪造评测分数与运行结果。

## 7. 脚本与自检

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python -B scripts/main.py scaffold|extract|data|render|export|merge|validate|checkpoint|budget`
- `python -B scripts/selftest.py`（合成案例端到端，退出码 0 为通过）

交付前必跑 `python -B scripts/selftest.py`，再跑一次 `main.py validate`。

## 8. 边界

只解决电池充放电/循环性能/倍率三类数据折线图；不做通用统计图、三维图、机制图。
没有真实数据时输出「材料不足」，不用示例数据填充正式产物。
