---
name: xrd-figure-check
description: XRD（X 射线衍射）图稿的自查与修复 Skill：解析 2θ/强度数据或既有图稿，按衍射学与期刊规范逐项检查（坐标轴、单位、hkl 标注、峰位、图例、归一化、数据异常），修复后输出可编辑 SVG 与合规导出件，并把每个结论落到 locator+逐字 quote 的证据链。适用 XRD 数据成图、图稿质检、标注修复；不用于物相定量（Rietveld）、晶粒尺寸计算或论文正文写作。
version: 1.0.0
---

# XRD 图稿自查与修复（xrd-figure-check）

## 1. 角色与何时使用

负责「XRD 材料 → 质检 → 修复后图稿 → 合规导出件」的完整链路：发现并解析
2θ/强度数据（CSV/TXT/DAT/XY 等）或既有图稿（PNG/PDF/SVG），按衍射学规则与
期刊排版要求逐项自查，修复后交付**可编辑 SVG 源文件**与真实导出的 PNG/PDF，
并把每个结论、数值、图元定位到材料的 `locator` + 逐字 `quote`。

判定成功看四点可检验标准：① 每个实体、数值、单位都能追溯回材料或金标准；
② 坐标轴/单位/图例/峰标注与所依据数据逐项一致，改数据可重绘；③ 交付物同时
含可编辑源文件与合规导出件（或诚实记录导出失败）；④ `result.json` 与题目
`output_contract` **逐字段对齐**，并含完整 `change_log`。

不适用：Rietveld 精修与定量相分析、晶粒尺寸/微应变计算、论文正文写作、海报版式。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、**output_contract**（可能为
  JSON-schema 式 / 字段映射式 / 字段名列表 / 条目列表，见
  `references/contract-guide.md`）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件由 `case.json` 指定或位于 `/input/`：表格数据（`.csv .txt .dat .xy .xye
  .ras .asc`）或图稿（`.png .jpg .pdf .svg`）。

**必须先读实际文件内容，禁止仅凭文件名脑补 2θ 量程、单位、峰位、hkl 或物相。**
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`，字段 = **题目 output_contract 的全部字段**
（逐一对齐，不丢键、不改名、不删未知字段）+ 本包扩展字段。核心骨架：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true,
                             "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "status": "ok|failed",
                    "tool": "rsvg-convert", "reason": ""}],
  "sources": [{"ref": "...", "path": "/input/...", "locator": "...", "used_for": "..."}],
  "uncertainty": [{"item": "...", "reason": "...", "impact": "...", "mitigation": "..."}],
  "pending_human": [], "errors": [], "degradations": [],
  "evidence_map": [{"id": "ev_001", "claim_kind": "data_check", "claim": "...",
                    "source_ref": "...", "locator": {"file": "...", "where": "..."},
                    "quote": "逐字原文", "status": "confirmed", "basis": "text",
                    "maps_to": ["..."], "notes": ""}],
  "provenance": [{"element": "...", "kind": "data|entity", "evidence_id": "...",
                  "source_ref": "...", "mapping": "...", "version": "v1",
                  "confirmed": true}],
  "change_log": [{"time": "ISO8601", "action": "...", "detail": "..."}],
  "runtime": {"started_at": "ISO8601", "case_keys": [],
              "contract_fields": [], "missing_contract_fields": []}
}
```

字段语义与对齐规则见 `references/contract-guide.md`，自查规则见
`references/xrd-checklist.md`。各数组为空时必须在 `uncertainty` 说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial) + /app/work |
| 1 抽取自查 | 3–7 min | ≤20 | 实际材料 → extraction_report + evidence_map + figure_spec |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec → SVG → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output
   --work /app/work`。读取失败也要先写 `status=partial` 骨架；该命令把
   output_contract 全部字段回填进 result.json。
2. **抽取与自查**：`python scripts/main.py extract ...` 发现材料、解析 2θ/强度数据、
   跑 `references/xrd-checklist.md` 的 A–D 类检查，写
   `/app/work/extraction_report.json`、`/app/work/evidence_map.json`（locator+逐字
   quote）与 `/app/work/figure_spec.json`，并把来源写回 result.json 的
   sources/provenance。图像类图稿无法自动解析时如实记 `uncertainty`/`pending_human`。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json
   --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg ...`；再
   `python scripts/main.py validate --result /app/output/result.json
   --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result ... --evidence
   /app/work/evidence_map.json --spec /app/work/figure_spec.json`，逐条过自查清单，
   修复轴标签/单位/图例不一致，补 limitations，置 status。

## 5. 证据溯源规范

- `evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文）；缺任一者
  validate 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、
  `not_reported`（材料未记载，用于显式负向核验「无单位/无峰标注」）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`，图元与证据可机器复核。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→质检→成图→导出」，不是套模板插画
- [ ] 坐标轴、单位、峰标注、图例与来源逐项一致（2θ≠θ、峰位在 apex、hkl 不张冠李戴）
- [ ] 图中不出现材料中不存在的物相/峰位/单位/PDF 卡号
- [ ] 图例项、配色、标记与数据文件分类和数值逐项一致
- [ ] evidence_map/provenance 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 figure_spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录各步骤产出量与返工轮次

**创新增益（15）**
- [ ] 2θ/强度解析 + 峰检出 + 异常扫描的方法可说明（core.py + 清单 A 类）
- [ ] 图例与 series 同源驱动，改数据不改图例代码
- [ ] validate 真实运行且校验 contract_fields 完整性

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺数据/缺导出器/坏 JSON 时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 自查清单/配色/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺数据文件 / 图像图稿无文本层 → 记 `uncertainty` + `pending_human`，不脑补数值。
- 坏 JSON / 坏编码 / 文件超 2MB → 捕获并记 `errors`/`degradations`，继续处理其余材料。
- 无导出器（rsvg-convert/inkscape/magick 均缺）→ 保留 SVG，`export_files` 记
  `failed+reason`，status=partial，**不伪造 PNG/PDF**。
- 空输入目录 → 退出码 0，写 `insufficient_evidence` 语义骨架，不抛异常。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不冒充 complete。

## 8. 脚本（仅 Python 标准库，外部渲染器经 subprocess 调用）

- `python scripts/main.py scaffold|extract|render|export|validate|merge`（参数见上文）
- `python -B scripts/selftest.py`：合成 XRD 案例端到端自检，含空输入/坏 JSON 降级
- 实现：`scripts/main.py`（薄调度层）、`scripts/core.py`（容错解析、契约回填、XRD
  自查、SVG 渲染、导出、校验）
