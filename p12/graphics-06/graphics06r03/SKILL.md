---
name: sci-battery-plot
description: 面向「电池充放电与循环性能作图」的可复用科研绘图 Skill。从材料（CSV/TSV/JSON 数据表或含表格的文本）抽取列角色，确定性生成分层可编辑 SVG 并导出 PNG/PDF，交付含证据溯源与自检的结果文件。本版侧重点为自检与确定性：scripts/selftest.py 逐条校验可勾选清单，并保证同一输入两次运行科学内容与交付物逐字节一致。适用于充放电电压曲线、循环容量与库仑效率等科研图表；不用于统计建模、海报美化或论文正文写作。
version: 2.0.0
---

# 电池充放电与循环性能作图（sci-battery-plot）

## 1. 角色与何时使用

负责「来源数据表 → 可编辑图稿 → 合规导出件」的完整链路：解析电池测试数据列，
识别循环数、容量、库仑效率、电压、电流、时间等角色，按固定图法布局并渲染
充放电电压曲线与循环性能图，交付分层可编辑 SVG 与可打开的 PNG/PDF，并逐条
填写 `result.json`。适用场景：充放电曲线、循环容量保持率、库仑效率、倍率性能
等科研图表。

不适用：统计建模与方法选择、海报封面、艺术插画、论文正文写作。判定成功不看
美观，只看五点可检验标准：① 每个数值与单位能追溯到材料；② 图例、配色、坐标
与数据逐项一致，改数据后可重绘；③ 交付物含可编辑 SVG 与真实导出件；④
`result.json` 回填题目 `output_contract` 全部字段；⑤ 同输入两次运行产物一致。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件由 `case.json` 指定路径，通常在 `/input/` 下；常见为 CSV/TSV/JSON
  数据表，也可能为含表格的 TXT/PDF。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补列名、单位、数值或
时间点。** PDF 无文本层时用 pdftoppm/OCR，并在 `sources` 标注「OCR 识别，需
人工复核」。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 `case.json` 的 `output_contract`
全部字段**（缺值给 `null`/`[]`/`{}`，不改名、不删未知键），并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg", "sha256": "sha256:..."}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
     "tool": "rsvg-convert", "note": ""}
  ],
  "provenance": [
    {"element": "s01", "kind": "series", "evidence_id": "ev_001",
     "source_ref": "cycling.csv", "mapping": "series -> evidence",
     "version": "v1", "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "series", "claim": "...", "source_ref": "cycling.csv",
     "locator": {"file": "cycling.csv", "columns": ["cycle", "discharge_capacity(mAh/g)"],
                 "row_range": [1, 3]}, "quote": "逐字表头与首若干行原文",
     "status": "confirmed", "basis": "data", "maps_to": ["s01"], "notes": ""}
  ],
  "sources": [{"ref": "cycling.csv", "used_for": ["series"]}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "artifact_hashes": {"figure.svg": "sha256:..."},
  "runtime": {"started_at": "ISO8601", "case_keys": [], "deterministic": true}
}
```

字段语义与图法见 `references/battery-plot-grammar.md`；可勾选核对清单见
`references/contract-checklist.md`。各数组为空时必须说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → extraction_report.json + dataset_*.json + figure_spec.json + evidence_map.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json |

具体步骤（脚本从 Skill 根目录用相对路径调用，全为标准库）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial/failed` 骨架。
2. **抽取数据**：`python -B scripts/main.py extract ...` 发现材料、解析 CSV/TSV/JSON，
   写 `extraction_report.json` 与 `dataset_*.json`。随后读实际数据，人工核对列角色
   与单位，形成图法清单（充放电曲线 / 循环性能 / 右轴库仑效率）。
3. **建图规范**：`python -B scripts/main.py build-spec ...` 生成 `figure_spec.json` 与
   `evidence_map.json`（每条含 locator + 逐字 quote）。**必须复核默认启发式**：列角色、
   单位、方向、子图编号，必要时直接编辑 `figure_spec.json`（这是可编辑事实源）。
4. **渲染**：`python -B scripts/main.py render --spec ... --svg /app/output/figure.svg`。
5. **导出与自检**：`python -B scripts/main.py export --svg ...`；再
   `python -B scripts/main.py validate --result ... --output-dir /app/output --case /input/case.json`。
6. **合并收尾**：`python -B scripts/main.py merge --result ... --evidence ... --spec ...`，
   逐条过 §5 清单，修复实体/方向/图例不一致，补 limitations，置 status。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果**
- [ ] 走通「材料→图稿→导出」，不是套模板插画
- [ ] 每个系列、方向、层级与来源一致（充电≠放电、左轴≠右轴、循环数不颠倒）
- [ ] 图中不出现材料中不存在的列名/浓度/时间点/单位
- [ ] 图例项、配色、坐标与数据表分类和数值逐项一致
- [ ] 覆盖系列、图例、轴标签、单位、子图编号等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源（locator + 逐字 quote）

**确定性（本版侧重点）**
- [ ] 布局、配色、刻度、图例顺序均为纯函数，不引入随机源
- [ ] JSON 用 sort_keys 规范序列化，数组按稳定键排序
- [ ] `SKILL_DETERMINISTIC=1` 下同一输入两次运行，result.json / figure.svg / figure_spec.json 逐字节一致
- [ ] `python -B scripts/selftest.py` 真实运行且退出码 0

**使用增益**
- [ ] 数据改动后能重绘（改 figure_spec.json 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益**
- [ ] 数据表驱动图例重绘（legend 与 series 同源）
- [ ] 列角色识别方法可说明（见 references/battery-plot-grammar.md）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺软件/导出失败时如实标注，不编造

**生态贡献**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 调色板/图例/导出预设/列角色规则可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

## 6. 确定性规范

确定性由三方面保证：渲染器为纯函数（固定调色板、nice 刻度、稳定排序）；全部
JSON 经 `sort_keys=True` 规范序列化；时间字段由环境变量 `SKILL_DETERMINISTIC=1`
固定为 `1970-01-01T00:00:00Z`。常态运行仅时间戳字段随墙钟变化，科学内容与
交付物（SVG/spec/evidence）逐字节一致；`selftest.py` 在确定性模式下做整包级
逐字节比对。PNG/PDF 是外部渲染器的栅格化结果，其字节依赖工具版本，规范交付物
以 SVG 与 JSON 为准。

## 7. 降级与诚实标注

- 缺 PDF 文本层 → 用 OCR/pdftoppm，在 `sources` 标注「OCR 识别，需人工复核」。
- 数据列无法识别 → `figure_spec.notes` 写 `no_recognized_plot_columns`，写
  `uncertainty`，不臆造列名与数值。
- 缺渲染器/缺字体 → 保留 SVG 源文件，`export_files` 记 `failed+reason`，
  `status=partial`，`font_check="none"`，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定的系列不画或标「推测」，绝不编造
  基因名/浓度/时间点/单位。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不得在 result.json 冒充
  完成；不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py build-spec --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python -B scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python -B scripts/main.py merge --result <result.json> --evidence <ev.json> --spec <spec.json> --work <dir>`
- `python -B scripts/main.py validate --result <result.json> --output-dir <dir> --case /input/case.json`

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。实现见
`scripts/main.py`（调度）与 `scripts/core.py`（全部实现）；不静默覆盖已有产物。
