---
name: battery-performance-plotter
description: 从电池测试数据（CSV/TSV/TXT/XLSX/JSON）自动识别充放电曲线与循环性能语义，按期刊规范渲染可编辑分层 SVG 并导出 PNG/PDF，同时给出列级溯源（locator+逐字表头）与自检。用于电池充放电曲线、容量/库仑效率循环图；不用于统计方法选择、电化学机理推导或论文正文写作。
version: 1.0.0
---

# 电池充放电与循环性能绘图（battery-performance-plotter）

## 1. 角色与适用场景

负责「电池测试数据表 → 绘图语义 → 可编辑图稿 → 合规导出件」的完整链路：自动识别
电压/容量/电流/循环/效率等列角色，区分充放电曲线（V–Capacity/Time，按循环分组）与
循环性能图（Capacity/CE–Cycle，CE 用右轴），生成轴标签带单位、图例、配色一致的 SVG。
不适用：统计方法选择、电化学机理解释、海报美化、论文正文。判定成功只看三点可检验标准：
① 每个系列都能追溯到数据文件的具体列与行数；② 轴标签/单位/图例与数据逐项一致；
③ 交付物同时含可编辑 SVG 与真实导出件，失败如实标注。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径与 `output_contract`。
- `/input/task.md`：题目总体要求。
- 数据文件由 `case.json` 指定或在 `/input/` 下自行发现（CSV/TSV/TXT/XLSX/JSON）。

**必须先读实际文件内容，禁止仅凭文件名脑补列名、单位、循环数与数值。** 坏编码/坏 JSON
必须降级不崩溃。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 `case.json` 中 `output_contract` 的全部键**
（缺值给 `null`/`[]`，不改名不删键），并至少包含：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true,
                             "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600,
                    "height_px": 1000, "status": "ok|failed", "note": ""}],
  "sources": [{"ref": "cycling.csv", "path": "/input/cycling.csv", "used_for": "循环性能"}],
  "provenance": [{"element": "series:1", "kind": "data_series",
                  "evidence_id": "ev_001", "source_ref": "cycling.csv",
                  "mapping": "y=..., x=..., source=...", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "data_mapping", "claim": "",
                    "source_ref": "", "locator": {"file": "", "x_col": "", "y_col": "",
                    "num_points": 0}, "quote": "", "status": "confirmed", "basis": "table",
                    "maps_to": ["ev_001"]}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图形语法见 `references/plot-rules.md`。各数组为空时必须在 uncertainty 中说明原因，
不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**；分四阶段，任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial)+/app/work |
| 1 抽取 | 3–7 min | ≤20 | 数据表 → figure_spec.json+evidence_map.json+sources/uncertainty |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold`。读取失败也先写 `status=partial/failed` 骨架。
2. **抽取数据**：`python scripts/main.py extract` 解析数据表，写
   `/app/work/figure_spec.json`（绘图语义+系列数据）与 `/app/work/evidence_map.json`
   （每系列的列级 locator + 逐字表头 quote），并回写 sources/uncertainty。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --out /app/output --work /app/work`
   （每张图渲染为 figure.svg、figure_2.svg …，并写 figure_outputs.json）。
4. **导出与自检**：`python scripts/main.py export --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --work /app/work`，
   逐条过 §6 清单，修复轴标签/单位/图例不一致，补 limitations，置 status。

## 5. 证据溯源规范（列级）

每个系列/数值/单位都能指回数据文件的具体列：

- `evidence_map` 每条含 `locator`（file + x_col + y_col + num_points + cycle）与
  `quote`（逐字表头+行数）；缺任一者 validate 报错。
- `status` 五态：`confirmed`（列映射直接来自数据）、`inferred`（单位按量级推断，notes 写依据）、
  `pending_human`（需人工）、`conflict`（两来源不一致）、`not_reported`（材料未记载）。
- 渲染器把 `evidence_id`/`source_ref` 写入 SVG 的 `data-evidence-id`/`data-source-ref`，
  图元与证据可机器复核；`basis="table"` 表示数据表列映射。
- 单位优先取表头括号原文（如 `mAh/g`、`V`），否则按量级推断并写入 uncertainty；不虚构数值。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「数据表→图稿→导出」，不是套模板插画
- [ ] 每个系列、方向、层级与来源一致（充放电曲线与循环图不混淆，CE 右轴不错位）
- [ ] 图中不出现数据表不存在的列名/单位/循环数
- [ ] 轴标签、单位、图例、配色与数据表分类和数值逐项一致
- [ ] 覆盖轴标题、刻度、图例、系列、溯源属性等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到列，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 列角色自动识别（voltage/capacity/current/cycle/time/efficiency）可说明（§5）
- [ ] 数据表驱动图例/轴标签重绘（label 与 series 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 配色/单位映射/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺渲染器（rsvg-convert/inkscape/cairosvg/magick 均无）→ 标准库光栅回退出 PNG（文字省略），
  `export_files` 记 `status=ok+note` 并在 `degradations` 标注；无法回退则 `status=failed`。
- 数据无法解析/无法推断绘图语义 → `status=failed`，`errors` 写原因，不伪造 PNG/PDF。
- 坏编码/坏 JSON → 捕获并记入 `errors`/`degradations`，继续处理其余材料。
- 材料缺失或矛盾 → 写 uncertainty；不确定的单位标「inferred」，绝不编造列名/单位/数值。
- 所有 limitations 写入 uncertainty 与 change_log，不冒充 complete；不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold|extract|render|export|merge|validate`（缺省
  `--input /input --out /app/output --work /app/work`）
- `python -B scripts/selftest.py` 自检（退出码 0 为通过）

各子命令语义见 `scripts/main.py` 顶部 docstring；实现见 `scripts/core.py`。
