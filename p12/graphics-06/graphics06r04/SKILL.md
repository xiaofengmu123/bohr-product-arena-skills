---
name: battery-plot
description: 从电池测试数据表（CSV/TXT/XLSX/JSON）自动抽取圈级与点级科学语义，生成可编辑、可溯源的分层 SVG 并导出 PNG/PDF 的科研绘图 Skill。支持三种图族：充放电曲线 gcd、循环性能双 Y 图 cycle_performance、倍率容量图 rate_capability。核心强化点是确定性重绘与诚实降级：坐标轴、图例、曲线全部由同一 figure_spec 驱动，改数据重跑即重绘；库仑效率不换算、缺失数据不编造。适用于电池充放电与循环性能作图；不用于 dQ/dV 求导、平滑、拟合、模型反演或海报美化。
version: 1.0.0
---

# 电池充放电与循环性能作图（battery-plot）

## 1. 角色与何时使用

把「电池测试数据表 → 可编辑图稿 → 合规导出件」沉淀为可复现链路：解析 CSV/TXT/XLSX/JSON
表格，判定图族，按图形语法布局坐标轴、图例、曲线，交付分层可编辑 SVG 与可打开的
PNG/PDF。适用：充放电曲线（GCD）、循环性能（容量/库仑效率双 Y）、倍率容量图。

不适用：dQ/dV 求导、平滑、拟合、EIS/GITT/XRD 谱图、模型反演、海报美化。判定成功不看美观，
只看三点可检验标准：① 图中每个系列、数值、单位都能追溯到数据文件与行号；
② 图例、坐标轴、曲线与所依据数据逐项一致，改数据后可重绘；
③ 交付物同时含可编辑源文件与合规导出件，缺工具/缺数据时如实标注。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`、可选 `plot_type`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（CSV/TXT/XLSX/JSON）由 case.json 指定路径，通常在 `/input/` 下，也扫描该目录。
**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补样品名、圈数、容量、效率或单位。**
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。表头语义归一化、
CE 单位、Branch 规则见 `references/input-schema.md`。

## 3. 输出契约

必须产出 `/app/output/result.json`，**包含 `case_id` 与题目 `output_contract` 的全部字段**
（原样回填，未知键保留，缺值给 null/[]，不改名、不删键），并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "plot_type": "gcd|cycle_performance|rate_capability",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg",
                             "layers": true, "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600,
                    "height_px": 1000, "dpi": 300, "status": "ok", "tool": "rsvg-convert"}],
  "provenance": [{"element": "series-s_0", "kind": "data_series",
                  "evidence_id": "ev_cap_0", "source_ref": "cycle.csv",
                  "mapping": "label=..., axis=y1, N points", "confirmed": true}],
  "evidence_map": [{"id": "ev_1", "claim_kind": "data_series", "claim": "...",
                    "source_ref": "cycle.csv", "locator": {"file": "...", "rows": "..."},
                    "quote": "表头+前3行逐字", "status": "confirmed",
                    "basis": "text", "maps_to": ["s_0"]}],
  "sources": [{"ref": "cycle.csv", "path": "/input/cycle.csv", "used_for": "cycle_performance"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "scaffold", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面语法见 `references/input-schema.md`；自检清单见 `references/checklist.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json + sources/uncertainty |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → export_records |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

脚本从 Skill 根目录用**相对路径**调用：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial` 骨架。
2. **抽取实体与数据**：`python scripts/main.py extract ...` 发现材料、解析表格、判定图族，
   写 `/app/work/extraction_report.json`、`/app/work/figure_spec.json`、
   `/app/work/evidence_map.json`（每条带 locator + 逐字 quote），并把来源写回 result.json。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json`，
   逐条过 checklist，修复方向/单位/图例不一致，置 status。
   也可 `python scripts/main.py run ...` 一键串联整条管线。

## 5. 证据溯源与科学口径

- `evidence_map` 每条必须含 `locator` 与逐字 `quote`；缺任一者 validate 报错。
- `status` 五态：`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`。
- 渲染器把 `evidence_id` / `source_ref` 写入 SVG 的 `data-evidence-id` / `data-source-ref`，
  图元与证据可机器复核。
- **CE 不换算**：percent 与 fraction 都保留原值，仅轴标题不同；不按数值大小猜单位。
- **Branch 是 GCD 选列唯一依据**：charge 行用 Charge 列、discharge 行用 Discharge 列，
  禁止按电流正负或轨迹方向猜分支；不把两分支拼接成跨分支线。
- 冲突信息不隐藏；不虚构引用、数值、单位；缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

见 `references/checklist.md`，五个维度：实际效果（40）、使用增益（25）、创新增益（15）、
可靠体验（10）、生态贡献（10）。交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺数据文件 / 空目录 → 落 partial 骨架，`uncertainty` 写明缺口，不编造曲线。
- 表头无法判定图族 / 关键列缺失 → `degradations` 记录，不硬凑。
- 缺 PNG/PDF 导出器（rsvg-convert/inkscape/magick/cairosvg 均无）→ 保留 SVG，
  `export_files` 记 `status=failed` + reason，`status=partial`，不伪造 PNG/PDF。
- 坏 JSON / 坏编码 / 超限文件 → 跳过并记录，不崩溃。
- 非数值 / 重复 / 矛盾 → 写 `uncertainty` 或 `pending_human`；不确定的系列不画或标注，
  绝不编造容量、效率、圈数、单位。
- 所有 limitations 写入 `uncertainty` 与 `change_log`；不伪造评测分数与运行结果。

## 8. 脚本与依赖

从 Skill 根目录调用，只用 Python 标准库（csv/json/zipfile/xml.etree/subprocess/math），
外部导出器经 subprocess 调用；路径全部用相对路径。

- `python scripts/main.py {scaffold|extract|render|export|validate|merge|run} ...`
- `python -B scripts/selftest.py`（合成数据自检，不预写正式答案）

运行环境约束：Python 3.9+；SVG 渲染不依赖第三方库；PNG/PDF 导出优先 rsvg-convert，
其次 inkscape / magick / cairosvg，全部缺失时按第 7 节降级。
