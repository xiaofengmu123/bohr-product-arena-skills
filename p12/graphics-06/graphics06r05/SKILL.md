---
name: battery-performance-plotter
description: 从电池测试数据表（CSV/TXT/JSON）抽取充放电与循环性能数据映射，自动判定图型并生成可溯源、分层可编辑的出版级 SVG（电压-容量、容量-圈数、库仑效率双轴），导出 PNG/PDF，并把 case.json 的 output_contract 逐键对齐写入 result.json（含 change_log）。本版强化输出契约完整：merge_contract 缺值不删键、validate 实测契约差分与产物可打开性。用于电池充放电/循环/倍率性能作图；不用于统计推断、机制示意图或论文正文写作。
version: 1.0.0
---

# 电池充放电与循环性能作图（battery-performance-plotter）

## 1. 角色与何时使用

负责「电池测试数据 → 可编辑图稿 → 合规导出件」的完整链路：解析数据表、按列角色
判定图型、按图形语法布局、把图例/颜色/坐标与数据逐项对齐，交付分层可编辑 SVG 与
可打开的 PNG/PDF，并产出字段完整的 `result.json`。

适用：电压-容量（充放电）曲线、容量/库仑效率对循环圈数（双轴）、倍率性能等。
不适用：统计推断与统计方法选择、机制示意图、海报美化、论文正文写作。

判定成功不看美观，只看四点可检验标准：① 图中每个实体/序列/数值/单位都能追溯到
数据表或 task.md 的逐字片段；② 图例、配色、坐标与数据逐项一致，改数据或改 spec
可重绘；③ 交付物同时含可编辑源文件与合规导出件；④ `result.json` 与
`output_contract` 逐键对齐且含 `change_log`。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料数据文件由 case.json 指定路径，通常在 `/input/` 下。**必须先读实际文件内容，
禁止仅凭文件名或领域标签脑补列含义、单位、圈数或数值。** 工作目录 `/app/work/`，
最终产物写 `/app/output/`（含 `result.json`）。数据表支持 CSV/TSV/空白分隔/JSON
表；Excel 若无可转换工具，记入 `errors` 并如实降级。

## 3. 输出契约

必须产出 `/app/output/result.json`，且**逐键对齐 case.json 的 `output_contract`**
（可为 dict 或其 `required`/`fields`/`result_fields` 列表）：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "fig1_cycle_performance.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "fig1_cycle_performance.svg", "kind": "svg",
     "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "fig1_cycle_performance.png", "format": "png", "width_px": 1600,
     "height_px": 1240, "dpi": 300, "color_space": "RGB",
     "font_check": "rasterized", "tool": "rsvg-convert", "ok": true}
  ],
  "provenance": [
    {"element": "ev_001", "kind": "data_mapping", "evidence_id": "ev_001",
     "source_ref": "cycle.csv", "mapping": "容量对圈数", "version": "v1",
     "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "data_mapping",
     "claim": "DischargeCapacity 对 Cycle", "source_ref": "cycle.csv",
     "locator": "cycle.csv | header: Cycle,DischargeCapacity(mAh/g),...",
     "quote": "Cycle,DischargeCapacity(mAh/g),CoulombicEfficiency(%)\n1,179.856,99.497",
     "status": "confirmed", "basis": "text", "maps_to": ["cycle.csv:series"],
     "notes": ""}
  ],
  "sources": [{"ref": "cycle.csv", "path": "/input/cycle.csv",
               "locator": "数据表", "used_for": "循环性能曲线"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "scaffold", "detail": "..."}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

对齐规则：`merge_contract` 保证契约要求键全部存在、缺值回填 `null`/`[]`、不删未知
键、不覆盖已有值；`validate` 用同一函数实测差分。数组为空时必须在对应字段或
`uncertainty` 说明原因，不得静默省略。图面语法见 `references/figure-grammar.md`，
自检清单见 `references/contract-checklist.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 数据表 → extraction_report.json + figure_spec.json + evidence_map.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → SVG → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取与建 spec**：`python scripts/main.py extract ...` 解析数据表写
   `/app/work/extraction_report.json`；再 `python scripts/main.py spec ...` 由表头
   关键词判定列角色与图型，写 `/app/work/figure_spec.json` 与
   `/app/work/evidence_map.json`。**读实际文本复核**：实体、序列、方向、轴单位、
   图例项逐条核对，修正 spec。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --out /app/output`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/fig1_xxx.svg ...`；
   再 `python scripts/main.py validate ...`。
5. **合并收尾**：`python scripts/main.py merge ...` 把 evidence/provenance 合并进
   result.json，回填契约字段，逐条过 `references/contract-checklist.md` 清单，
   修复方向/图例/轴单位不一致，补 limitations，置 status。兜底可 `run` 一次跑通。

## 5. 证据溯源规范

每个关键序列/轴/数值都必须能指回材料的逐字片段：

- `evidence_map` 每条必须含 `locator`（结构化定位：文件 + 表头/行列）与
  `quote`（逐字数据片段）；缺任一者，`validate` 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写
  推理）、`pending_human`、`conflict`（两来源不一致都记录）、`not_reported`。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`，图元与证据可机器复核。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

完整可勾选清单与命令见 `references/contract-checklist.md`。核心项：

- [ ] 走通「数据表→图稿→导出」，非套模板插画
- [ ] 每个序列、方向、层级与来源一致（充放不倒置、左右轴不串、圈数不重复）
- [ ] 图中不出现材料中不存在的数值/单位/时间点
- [ ] 图例项、配色、线型与数据表分类和数值逐项一致
- [ ] 契约字段逐键对齐 output_contract，change_log 非空且如实
- [ ] evidence_map 每条可定位到来源，可独立复核
- [ ] 数据改动后重跑 spec+render 可重绘；输出 SVG 可编辑
- [ ] `python -B scripts/selftest.py` 退出码 0（交付前必跑）

## 7. 降级与诚实标注

- 缺导出器（rsvg-convert/inkscape/ImageMagick）→ 保留 SVG 源文件，
  `export_files` 记 `ok=false`+reason，status=partial，**不伪造 PNG/PDF**。
- 缺字体 → 用通用 sans-serif 并写 uncertainty；无法嵌入则如实记录。
- 数据缺失或矛盾 → 写 uncertainty；不确定的序列不画或标「推测」，绝不编造数值/单位。
- Excel 无转换工具、文件过大(>2MB)、坏 JSON → 记入 errors/degradations，继续处理
  其余材料，不让进程崩溃。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部转换器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py spec --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --out <dir>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --input /input --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --input /input --work /app/work --result <result.json> --evidence <ev.json> --spec <spec.json>`
- `python scripts/main.py run --input /input --out /app/output --work /app/work`
- `python -B scripts/selftest.py`（交付前自检）

## 9. 维护与边界

- 只解决一类任务：电池性能数据 → 图稿。列角色与图型判定规则集中在
  `references/figure-grammar.md`，新增图型时改 `core.py:ROLE_PATTERNS` 与
  `_build_one_spec`，不改调用契约。
- 无真实数据时输出 `insufficient_evidence` 并列出缺口，不用示例填充。
- 交付给他人前，在无 rsvg-convert 与有 rsvg-convert 两种环境各跑一次，确认降级
  路径与导出路径都稳定。
