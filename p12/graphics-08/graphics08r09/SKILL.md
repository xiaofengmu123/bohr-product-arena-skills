---
name: bio-count-errorbar
description: 生物实验样本计数与误差线绘图 Skill：从数据表/JSON 抽取分组观测与统计量，计算 mean/SD/SEM/95%CI（t 分布），生成分层可编辑 SVG（柱状图+误差线+散点+n 标注）并导出 PNG/PDF，全程证据溯源与契约自检。用于样本计数、重复测量与误差线图；不用于机制示意图、海报美化或论文正文写作。
version: 3.0.0
---

# 生物实验样本计数与误差线（bio-count-errorbar）

## 1. 角色与何时使用

把「分组样本数据 → 统计量 → 可编辑图稿 → 合规导出件」走通：抽取各组观测值与
误差信息，按图形语法布局，交付可编辑 SVG 与真实 PNG/PDF，并让每个数值可溯源。
适用：样本计数柱状图、重复测量的 mean±SD/SEM/CI、叠加散点展示样本量与 n 标注。

不适用：机制/流程示意图、统计方法选择、海报美化、论文正文。判定成功只看三点可
检验标准：① 每个实体、关系、数值、单位都能追溯到材料或金标准；② 图例、配色、
误差线与数据逐项一致，改数据可重绘；③ 交付物同时含可编辑源文件与可打开的导出件。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、可选内联数据、材料路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（CSV/TSV/JSON/TXT，可为 PDF 文本层）由 case.json 或目录扫描发现，通常在
`/input/` 下。**必须先读实际文件内容，禁止仅凭文件名脑补分组名、样本量、均值或
单位。** 工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：先回填 case.json `output_contract` 的**全部键**
（缺值给 `null`/`[]`，不改名、不删键），再保证以下字段齐全：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 0, "height_px": 0,
    "dpi": 96, "color_space": "RGB", "font_check": "rasterized", "tool": "", "note": ""}],
  "provenance": [{"element": "ev_001", "kind": "mean", "evidence_id": "ev_001",
    "source_ref": "data.csv", "mapping": "", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "mean", "claim": "", "source_ref": "data.csv",
    "locator": "data.csv:table", "quote": "逐字数据", "status": "confirmed",
    "basis": "data", "maps_to": ["ev_001"], "notes": ""}],
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [], "change_log": [],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

`evidence_map` 每条必须含 `locator` 与 `quote`；`provenance.element` 与 SVG 上的
`data-evidence-id` 一一对应，可机器复核。字段语义与图面语法见
`references/grammar.md`。空数组不得静默省略，须在 `uncertainty` 说明原因。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。**前 3 分钟内必须先落盘一版 result.json
（status=partial），之后只做增量改进**，任何阶段都不等收尾才写文件。

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) |
| 1 抽取 | 3–7 min | ≤20 | 材料 → figure_spec.json + evidence_map.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 → 修复 → 终版 result.json |

步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取**：`python scripts/main.py extract ...` 发现材料、解析数据表/JSON，计算
   mean/SD/SEM/CI，写 `/app/work/figure_spec.json` 与 `/app/work/evidence_map.json`。
   随后**读实际数据核对清单**：分组、n、均值、误差类型、单位、图例项；有歧义时改
   figure_spec.json（改数据重跑 render 即可重绘）。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`。
5. **自检与收尾**：`python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`，
   再 `python scripts/main.py merge --result ... --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json`。
   逐条过 §5 清单，修复实体/方向/图例不一致，补 limits，置 status。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→统计量→图稿→导出」，不是套模板插画
- [ ] 每组 n、均值、误差类型与来源一致（SD/SEM/CI 不混用，抑制≠激活等方向不颠倒）
- [ ] 图中不出现材料中不存在的分组名/样本量/时间点/单位
- [ ] 图例、配色、误差线与数据表逐项一致；散点与 n 标注反映真实样本数
- [ ] 覆盖标题、轴标题、刻度、图例、n 标注、误差线说明等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源（locator + quote），可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 figure_spec.json 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 数据表→统计量抽取方法可说明（SD/SEM/CI 的 t 分布计算见 core.py）
- [ ] 数据驱动图例重绘（legend 与 series 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 配色/图例/误差线规范可复用（见 references/grammar.md）
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 降级与诚实标注

- 缺数据/缺 case.json → 写合法骨架，`status=partial/failed`，`uncertainty` 说明缺口，不编造数值。
- 缺 PDF 文本层 → 尝试 pdftotext；失败则 sources 标「OCR/需人工复核」，数值不猜测。
- xlsx/xls 无标准库解析 → 记 `uncertainty`，提示转 CSV；图片材料只做参考不 OCR。
- 缺渲染器 → 保留 SVG 源文件，用纯标准库光栅化降级出 PNG/PDF；`font_check` 标
  `rasterized`，非 ASCII 文本转写并在 `export_files.note` 说明。
- 导出失败 → export_files 记 `status=failed` + reason，`status=partial`，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定的实体不画或标「推测」，绝不编造分组名/
  样本量/浓度/时间点/单位。不伪造评测分数与运行结果。
