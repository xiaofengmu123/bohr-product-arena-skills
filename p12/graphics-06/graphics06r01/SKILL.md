---
name: battery-performance-plotter
description: 从电池测试数据表（CSV/TXT）自动识别充放电曲线与循环性能两类数据，抽取数据序列与列映射，生成可溯源、可编辑的分层 SVG 科研图，并完成 PNG/PDF 导出与期刊参数自检。核心强化点是证据溯源：每条数据序列、轴映射与关键数值都带结构化 locator（文件/表头行/数据行范围/列名/列号）与逐字 quote（表头原文+抽样数据行），图元通过 data-evidence-id 回指证据。适用于电池充放电曲线、循环性能/库伦效率图；不用于统计建模、海报美化或论文正文写作。
version: 2.0.0
---

# 电池充放电与循环性能作图（battery-performance-plotter）

## 1. 角色与何时使用

负责「电池测试数据表 → 可编辑图稿 → 合规导出件」的完整链路：发现并解析
CSV/TXT 数据表，识别充放电曲线与循环性能两类数据，按期刊惯例布局坐标轴、
图例、颜色与标记，交付分层可编辑 SVG 源文件与可打开的 PNG 导出件。

适用：电池充放电曲线（电压–容量）、循环性能（容量–圈数，含库伦效率右轴）。
不适用：统计数值计算、海报/封面版式、艺术插画、论文正文与文献综述。

成功判定不看美观，只看三点可检验标准：① 图中每个曲线、坐标轴、单位、图例项
都能追溯到材料或数据表；② 图例、配色、标记与所依据数据逐项一致，改数据后
可重绘；③ 交付物同时含可编辑源文件与合规导出件，result.json 满足契约。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料/数据文件路径、输出约束
  （`output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。

数据文件由 `case.json` 指定或直接放在 `/input/` 下，常见为 CSV/TXT/TSV。
**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补化学式、容量、电压、
循环数或单位。** 标准库不解析二进制表格（xls/xlsx）；无文本层时如实标注
`not_reported`。工作目录 `/app/work/`，最终产物写 `/app/output/`。

## 3. 输出契约

必须产出 `/app/output/result.json`：先原样回填 `case.json.output_contract`
全部字段（缺值 `null`/`[]`，不改名不删未知键），再增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000, "dpi": 300, "color_space": "RGB", "font_check": "rasterized", "tool": "stdlib-rasterizer", "note": ""}],
  "plot_spec": {"path": "figure_spec.json", "kind": "json"},
  "data_index": {"path": "data_index.json", "kind": "json"},
  "provenance": [{"element": "cycle.discharge", "kind": "data_series", "evidence_id": "ev_014", "source_ref": "cycle_data.csv", "mapping": "panel=cycle label=Discharge", "version": "v1", "confirmed": true}],
  "evidence_map": [
    {"id": "ev_014", "claim_kind": "data_series", "claim": "…", "source_ref": "cycle_data.csv",
     "source_path": "/input/cycle_data.csv",
     "locator": {"kind": "csv_column", "file": "cycle_data.csv", "header_row": 1,
                 "data_rows": [2, 10], "column": "discharge_capacity", "column_index": 3},
     "quote": "cycle,charge_capacity,discharge_capacity,coulombic_efficiency",
     "sample_rows": [{"row": 2, "text": "1,150.2,148.9,99.1"}],
     "unit": "mAh/g", "transform": {"kind": "raw"}, "status": "confirmed", "basis": "csv_row",
     "maps_to": ["cycle.discharge"], "notes": ""}
  ],
  "sources": [{"ref": "cycle_data.csv", "path": "/input/cycle_data.csv", "locator": "cycle_data.csv:discharge_capacity", "used_for": "data_series"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面规则见 `references/battery-plot-spec.md` 与
`references/contract-checklist.md`。各数组为空时必须在对应字段或
`uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际数据表 → data_index + evidence_map + figure_spec + sources/uncertainty |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用，纯 Python 标准库）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取数据**：`python scripts/main.py extract …` 发现材料并解析 CSV/TXT，
   写 `/app/work/data_index.json` 与 `/app/work/evidence_map.json`。
   随后读实际数据，形成可核对清单：数据序列、列映射（cycle/voltage/capacity/CE）、
   单位、图例项。每条写 locator + 逐字 quote，并把来源写回 result.json 的
   provenance/sources。
3. **生成 spec**：`python scripts/main.py spec --out /app/work/figure_spec.json …`。
4. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
5. **导出与自检**：`python scripts/main.py export --svg … --spec …`；再
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py merge --result … --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json`，
   逐条过 §6 清单，修复曲线/轴/图例不一致，补 limitations，置 status。

## 5. 证据溯源规范（本包侧重点）

每个关键结论/数据序列/数值都必须能指回材料逐字片段，且结构比通用图包更细：

- `evidence_map` 每条必须含 **`locator`（结构化对象）** 与 **`quote`（逐字原文）**；
  缺任一者，validate 直接报错。locator 含 `kind/file/header_row/data_rows/
  column/column_index`，不再用自由文本 page/anchor。
- `quote` 为表头逐字原文；数据行逐字原文写入 `sample_rows`（含行号与解析键值）。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes
  写推理，如 step 缺失时按电压单调性切分充/放）、`pending_human`（需人工）、
  `conflict`（两来源不一致，都记录）、`not_reported`（材料未记载，用于显式
  负向核验「无 CE 列/无电压列」）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`，图元与证据可机器复核；SVG 内嵌 `metadata#plot-geometry`
  几何 JSON，使 SVG 自带可重绘信息（`render` 与内置 PNG 光栅化同源）。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→数据解析→成图→导出」，不是套模板插画
- [ ] 每个曲线、轴、方向、单位、图例与来源一致（充≠放、电压轴与容量轴不倒置、左轴与右轴不混用）
- [ ] 图中不出现材料中不存在的化学式/容量/电压/循环数/单位
- [ ] 图例项、配色、标记与数据表分类和数值逐项一致
- [ ] 覆盖曲线、图例、坐标轴标注、单位、子图标题等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 表格→数据序列的抽取方法可说明（§5）
- [ ] 数据表驱动图例重绘（legend 与 series 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 列名规则/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 case.json → 写 `status=partial`，`uncertainty` 说明，退出码 0，不崩溃。
- 坏 JSON/坏编码 → 捕获记 `errors`/`degradations`，继续处理其余材料。
- 超限文件(>2MB) → 跳过并记 `degradations`。
- 二进制表格(xls/xlsx) → 标准库不解析，`evidence.status=not_reported`，不编造数值。
- 缺外部 SVG→PNG 渲染器 → 内置纯标准库光栅化产出 PNG，`tool=stdlib-rasterizer`。
- 缺 SVG→PDF 渲染器 → `export_files` 记 `failed+reason`，保留 SVG，不伪造 PDF。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定的列/数值不画或标「推测」，绝不编造。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py spec --input /input --out /app/work/figure_spec.json --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir> [--spec <spec.json>]`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --evidence <evidence_map.json> --spec <figure_spec.json> --work <dir>`
- `python -B scripts/selftest.py`
