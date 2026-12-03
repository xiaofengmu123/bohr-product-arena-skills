---
name: sci-figure-patch
description: 对科研图（SVG/PDF）做局部修改并保护连续版本：只改被指令点名的图元，未点名图元逐字保留；v0 原件与每次修改的 append-only 台账（change_log）同步留存；result.json 逐字段对齐 case.json 的 output_contract。用于改图例、改标签、改颜色、改箭头方向、补/删元素等编辑任务；不用于统计计算、海报美化或论文正文写作。
version: 3.0.0
---

# 科研绘图·局部修改与连续版本保护（sci-figure-patch）

## 1. 角色与何时使用

本包把「编辑既有科研图」做成可复核、可回滚、可复现的流程。与「从零生成图」的包相反，
**默认路径是局部修改而非重画**：把改动控制在被指令点名的图元内，其余图元逐字保留，
并用逐图元 diff 证明改动最小化。同时把版本链当作第一性产物：v0 原件永不覆盖，每次修改
追加一条 append-only 台账，可回溯、可回滚、可机器复核。

适用：改图例/坐标轴标签、改颜色/线型、改箭头方向、修正错别字、补一个子图或图例项、
按评审意见做局部修订。不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画、
论文正文与文献综述。

成功不看美观，只看三点可检验标准：① 被改图元能指回指令逐字原文（locator + quote）；
② 未点名图元与 v0 逐字一致，diff 能证明改动最小化；③ 每次修改都落一条版本台账，
v0 原件与全部历史版本可查、可打开、可回滚。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明（instructions）、材料文件路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（既有 SVG/PDF/PNG 图、数据表、说明文字）由 `case.json` 指定路径，通常在
`/input/` 下。**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补标签、颜色、
基因名、浓度、时间点或单位。** PDF 无文本层时用 pdftotext/pdftoppm 或 OCR，并如实
标注识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`。**先把 `case.json` 的 `output_contract` 全部字段
原样回填**（缺值给 `null`/`[]`，不改名、不删未知键），再补标准字段：

```json
{
  "case_id": "缺失填 unknown",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "versions/figure.v1.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "versions/figure.v1.svg", "kind": "svg", "layers": true,
     "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
     "tool": "rsvg-convert", "ok": true, "error": ""}
  ],
  "provenance": [
    {"element": "#legend-a", "kind": "edit", "evidence_id": "ev_001",
     "source_ref": "case.json", "version": "v1", "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim_kind": "edit", "claim": "把图例 group A 改为 Group A",
     "source_ref": "case.json", "locator": "case.json>instructions[0]",
     "quote": "逐字指令原文", "status": "confirmed", "basis": "text",
     "maps_to": ["#legend-a"], "notes": ""}
  ],
  "sources": [{"ref": "figure.svg", "path": "/input/figure.svg", "used_for": "既有图原件"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [
    {"time": "ISO8601", "version": "v1", "action": "edit", "detail": {
      "evidence_id": "ev_001", "locator": "case.json>instructions[0]",
      "quote": "逐字指令原文",
      "diff": {"changed": 1, "added": 0, "removed": 0, "unchanged": 47},
      "changed_elements": ["#legend-a"],
      "files": {"edited": "versions/figure.v1.svg",
                "patch": "patches/patch.v1.json"}}}
  ],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "output_contract": {}}
}
```

字段语义与版本规则见 `references/versioning-rules.md`；逐条核对清单见
`references/contract-checklist.md`。空数组不得静默省略，必须在对应字段或
`uncertainty` 中说明原因。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取定位 | 3–7 min | ≤20 | 既有图 → 图元/文本清单 + evidence_map + edit 计划 |
| 2 修改导出 | 7–12 min | ≤20 | edit 计划 → 新版 SVG → diff/台账 → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本一律从 Skill 根目录用**相对路径**调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 status=partial/failed 骨架，绝不空手等收尾。
2. **发现并定位**：`python scripts/main.py analyze ...` 扫描材料、抽取 SVG 的图元统计
   与文本清单（locator + 逐字文本），写 `/app/work/extraction_report.json`。据此确定
   要改的最小图元集，每条指令写 `/app/work/evidence_map.json`（locator + quote）。
3. **局部修改**：优先 `python scripts/main.py patch --svg <in> --patch <patch.json>
   --out /app/output/versions/figure.v1.svg`；或直接写新版 SVG。然后
   `python scripts/main.py diff --old <in> --new <out>` 确认 diff 最小、未改动图元
   unchanged 计数达标。
4. **版本落账**：写 `/app/work/version_spec.json`（version/evidence_id/locator/quote），
   `python scripts/main.py version --old <in> --new <out> --meta ...` 自动保护 v0 原件、
   写 patch 记录、追加 append-only 台账。
5. **导出与自检**：`python scripts/main.py export --svg ...`，再
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py merge --result ... --evidence ... --work ...`，
   把 evidence_map/provenance/change_log 合并进 result.json，逐条过 §6 清单，置 status。
   交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 5. 局部修改与版本保护规范（本包侧重点）

- **最小改动**：每条修改都经 diff 引擎核对，`changed/added/removed` 只应包含被指令
  点名的图元；`unchanged` 计数用于证明其余图元与 v0 逐字一致。若 diff 显示大范围改动，
  说明误伤未点名图元，必须回退重做。
- **证据溯源**：每条修改的 `evidence_map` 必须含 `locator`（结构化定位）与 `quote`
  （逐字指令原文），缺任一者 validate 报错。五态 status：`confirmed` / `inferred` /
  `pending_human` / `conflict` / `not_reported`。
- **版本链**：v0 原件固定存 `versions/original.svg`，只在首次复制、之后永不覆盖；
  每次修改生成 `versions/figure.<version>.svg` 与 `patches/patch.<version>.json`，
  台账 append-only，同名版本重跑只替换该条、其余历史保留。
- **冲突不隐藏**：同一图元收到两条矛盾指令时，两条都记录并标 `conflict`；不虚构引用、
  DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「既有图 → 局部修改 → 版本台账 → 导出」，不是套模板重画
- [ ] 只改被指令点名的图元，diff 证明改动最小、未点名图元 unchanged 计数达标
- [ ] 改后的标签/颜色/箭头方向与指令逐字一致（改标签不改错、改方向不倒置）
- [ ] 不出现材料中不存在的基因名/浓度/时间点/单位，图例与数据逐项一致
- [ ] 覆盖 case.json 要求输出的全部文件与 result.json 字段
- [ ] evidence_map/change_log 每条都能定位到指令原文，可独立复核

**使用增益（25）**
- [ ] 改 patch.json 重跑 patch 能稳定重出同结果（确定性，无随机量）
- [ ] 输出可编辑 SVG，改标签不整张重画；v0 原件与历史版本可查可回滚
- [ ] change_log 如实记录每轮修改、返工与 diff 统计

**创新增益（15）**
- [ ] 「局部修改→逐图元 diff→版本台账」的方法可说明（§5）
- [ ] 版本链与 change_log 同源（台账即日志，不手写两份）
- [ ] 契约回填与 validate 真实运行（`output_contract` 字段逐一校验）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次局部修改出图
- [ ] 重复运行结果一致，异常可识别可处置
- [ ] 缺数据/缺渲染器/导出失败时如实写 degradations 与 uncertainty，不编造

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] patch/版本台账/导出预设可复用，脚本仅依赖 Python 标准库
- [ ] 沉淀可分享的编辑案例与经验（不预写正式答案）

## 7. 降级与诚实标注

- 无 SVG 矢量源（只有 PDF/PNG）→ PDF 用 pdftocairo/mutool 转 SVG 并标「转换自 PDF，
  布局可能偏移，diff 需人工复核」；纯位图无法局部矢量编辑时降级为标注图或重绘，写
  `degradations`，不伪造矢量编辑。
- 缺 PDF 文本层 → 用 OCR/pdftoppm，sources 标「OCR 识别，需人工复核」。
- 缺渲染器（rsvg-convert/inkscape 均无）→ 保留 SVG 源文件，export_files 记 `ok=false`
  + reason，status=partial，**不伪造 PNG/PDF**。
- 材料缺失或指令矛盾 → 写 uncertainty；不确定的图元不改或标「推测」，绝不编造
  基因名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty/change_log，不得在 result.json 冒充完成；不伪造
  评测分数与运行结果。

## 8. 脚本

从 Skill 根目录用相对路径调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py analyze --input /input --out /app/output --work /app/work`
- `python scripts/main.py patch --svg <in.svg> --patch <patch.json> --out <out.svg> --work /app/work`
- `python scripts/main.py diff --old <a.svg> --new <b.svg>`
- `python scripts/main.py version --old <in.svg> --new <out.svg> --meta <version_spec.json> --out /app/output --work /app/work`
- `python scripts/main.py export --svg <out.svg> --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --out <out.svg>`（仅无既有图时兜底）
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --work /app/work`
- `python -B scripts/selftest.py`（自检，退出码 0 为通过）
