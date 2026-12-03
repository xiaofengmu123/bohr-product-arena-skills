---
name: bio-count-errorbar
description: 从生物实验数据表（分组、样本计数 n、均值、SD/SEM/CI 或原始个体值）抽取统计量，生成可溯源、可编辑的分层 SVG 柱状/散点图（含误差线与 n 标注），并导出 PNG/PDF 与合规 result.json。核心强化为时间预算与早落盘：900 秒/64 次请求按阶段拆解，前 3 分钟先写 partial 结果骨架，之后只做增量改进；每项统计量带 locator 与逐字 quote，图元与证据通过 data-* 属性互指。
version: 1.0.0
---

# 生物实验样本计数与误差线（bio-count-errorbar）

## 1. 角色与适用场景

负责「生物实验数据表 → 统计量 → 可编辑图稿 → 合规导出件」的完整链路：解析
分组列、样本计数 n、均值与误差（SD/SEM/95%CI）或原始个体值，按确定性布局
绘制柱状图/散点图并标注误差线与 n，交付分层可编辑 SVG 与可打开的 PNG/PDF，
最后写满 output_contract 的 result.json。

适用：样本计数柱状图、误差线图、个体值散点图、均值±误差图。
不适用：机制通路示意、文献综述、海报美化、需要假设检验的统计推断。

判定成功不看美观，只看三点可检验标准：
① 每个 n / mean / 误差值都能追溯到材料逐字单元格；
② 图例、误差线类型、坐标与数据逐项一致，改 spec 重跑 render 即可重绘；
③ result.json 字段完整、产物真实存在、SVG 可解析、PNG 魔数正确。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`、
  可能内嵌 `data`/`table`/`values` 数据。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（CSV/TSV/Markdown 表/JSON/PDF）由 case.json 指定或直接位于
`/input/` 下。**必须先读实际文件内容，禁止仅凭文件名脑补组名、n、均值、
误差或单位。** PDF 用 pdftotext 抽取；无文本层时在 sources 标「OCR 或
解析失败，需人工复核」。工作目录 `/app/work/`，最终产物写 `/app/output/`。

## 3. 输出契约

必须产出 `/app/output/result.json`：回填题目 `output_contract` 的全部键，
并增补本包字段。主产物 `figure.svg`、`figure.png`（PDF 为尽力而为）。

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true,
     "editable_text": true, "note": "分层可编辑主产物"}],
  "export_files": [
    {"path": "figure.png", "format": "png", "ok": true, "tool": "",
     "note": ""},
    {"path": "figure.pdf", "format": "pdf", "ok": false,
     "tool": "none", "note": "无可用 PDF 渲染器"}],
  "provenance": [
    {"element": "g1", "kind": "group", "evidence_id": "ev_001",
     "source_ref": "data.csv", "mapping": "label=... n=... mean=... error=...",
     "version": "v1", "confirmed": true}],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "datum", "claim": "...",
     "source_ref": "data.csv", "locator": {"table": "data.csv", "row": 0,
       "columns": ["group", "n", "mean", "sd"]},
     "quote": "Control, 12, 1.05, 0.21", "status": "confirmed",
     "basis": "text", "maps_to": ["g1"], "notes": ""}],
  "sources": [{"ref": "data.csv", "path": "/input/data.csv",
               "locator": "table rows", "used_for": "样本计数/均值/误差线"}],
  "uncertainty": [], "pending_human": [], "errors": [],
  "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面语法见 `references/contract-checklist.md` 与
`references/figure-grammar.md`。数组为空时必须在 uncertainty 说明原因，
不得静默省略；未知契约键原样回填，不改名、不删除。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，按四阶段拆解；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 早落盘 | 0–3 min | ≤8 | case.json+task.md → result.json(partial)+/app/work |
| 1 抽取 | 3–7 min | ≤20 | 材料 → figure_spec.json + evidence_map.json + sources/uncertainty |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用，`--input/--out/--work` 缺省
为 `/input`、`/app/output`、`/app/work`）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取与建 spec**：`python scripts/main.py extract ...` 写
   `/app/work/extraction_report.json`；`python scripts/main.py build ...` 解析
   长表/宽表/内嵌 JSON，计算 n/mean/SD/SEM/CI，写 `/app/work/figure_spec.json`
   与 `/app/work/evidence_map.json`（每条含 locator + 逐字 quote）。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --spec /app/work/figure_spec.json --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --input /input --work /app/work`，
   逐条过 §6 清单，修复方向/误差线类型/图例不一致，补 limitations，置 status。

**一键路径**：不确定分步时直接 `python scripts/main.py run --input /input --out /app/output --work /app/work`，
内部先落 partial 骨架、再抽取→渲染→导出→合并→校验；任一步失败都保留合法
result.json 并如实置 status。

## 5. 证据溯源规范

- `evidence_map` 每条必须含 `locator`（表格名+行号+列名）与 `quote`（逐字
  源单元格，逗号拼接）；缺任一者，validate 报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，
  notes 写推理）、`pending_human`、`conflict`（两来源不一致都记录）、
  `not_reported`（材料未记载，用于显式负向核验「无误差/无 n」）。
- 图元写 `data-group`/`data-role`/`data-evidence-id`，与 evidence `maps_to`
  互指，可机器复核。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或
  not_reported，绝不脑补组名、n、浓度、时间点或单位。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「数据表→统计量→图稿→导出」，不是套模板插画
- [ ] 每组 n/mean/误差与源单元格一致；误差线类型（SD/SEM/CI）标注正确
- [ ] 图中不出现材料不存在的组名、n、浓度、时间点或单位
- [ ] 图例、坐标刻度、柱高/散点位置与数据逐项一致
- [ ] 覆盖分组标签、n 标注、误差线、坐标轴、单位、标题、图例等必要元素
- [ ] provenance/evidence_map 每条可定位到来源，可独立复核

**使用增益（25）**
- [ ] 改 spec 重跑 render 即可重绘；改数据不整张重画
- [ ] 输出可编辑分层 SVG，改标签文本即可
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文字/表格→统计量的抽取方法可说明（§5 + figure-grammar.md）
- [ ] figure_spec.json 同时驱动 SVG 与 PNG，图例与数据同源
- [ ] validate 真实运行，产物可打开性被检查

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图；`run` 一键可复现
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] 配色/布局/误差线规范/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 case.json → 先写 `case_id=unknown` 骨架，status 如实，不崩溃。
- 坏 JSON/坏编码 → 容错读取并记录 errors/degradations，继续处理其余材料。
- 缺 PDF 文本层 → pdftotext 失败时 sources 标「解析失败，需人工复核」。
- 缺渲染器 → PNG 用纯 Python 位图兜底（ASCII/CJK 部分字符以占位符显示），
  export_files 记真实 tool；PDF 导出失败记 `ok=false` + reason，不伪造。
- 材料缺误差或 n → uncertainty 显式记录，不脑补；不确定的组不画或标
  「推测」。
- 所有 limitations 写入 uncertainty/change_log，不在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py build --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --spec <spec.json> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --evidence <ev.json> --spec <spec.json> --input /input --work <dir>`
- `python scripts/main.py run --input /input --out /app/output --work /app/work`
- `python -B scripts/selftest.py`

参考：`references/figure-grammar.md`（图表语法与统计量）、
`references/contract-checklist.md`（契约与自检清单）。
