---
name: xrd-figure-audit
description: 对 XRD 衍射图稿做逐项自查与修复：解析 2θ–强度数据，核对坐标轴/单位/峰位标注/标准卡片(PDF#)/图例一致性，生成分层可编辑 SVG 并导出 PNG/PDF，全程证据溯源（locator + 逐字 quote）。适用于 XRD 谱图检查、修复与规范导出；不用于物相定量计算、晶体结构解析或非 XRD 图表美化。
version: 1.0.0
---

# XRD 图稿自查与修复（xrd-figure-audit）

## 1. 角色与何时使用

负责「XRD 材料 → 逐项自查 → 修复重绘 → 合规导出」完整链路。判定成功不看美观，
只看三点可检验标准：① 图中每个 2θ、强度、物相、hkl、单位都能追溯到材料逐字
片段；② 坐标轴、单位、峰位标注、标准卡片编号与数据逐项一致，改 spec 可重绘；
③ 交付物同时含可编辑 SVG 源文件与真实导出件（PNG/PDF）。

适用：XRD 谱图检查与修复、峰位/hkl 标注、标准卡片竖线、期刊格式规范导出。
不适用：物相定量（Rietveld/内标法）、晶体结构解析、非 XRD 图表、海报美化。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract` 输出约束。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件由 case.json 指定路径，通常在 `/input/` 下：XRD 数据
  （`.txt/.csv/.dat/.xy/.xrd/.ras`）、待修复图稿（`.svg/.png/.pdf`）、可选规格
  （`.json`，含标准卡片峰表）。

**必须先读实际文件内容，禁止仅凭文件名脑补 2θ、强度、物相、hkl 或单位。**
PDF 无文本层时用 `pdftoppm`/OCR，并在 sources 标「OCR 识别，需人工复核」。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：回填题目 `output_contract` 的全部字段（缺值给
`null`/`[]`，不改名、不删未知键），并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "system", "tool": "rsvg-convert",
     "note": ""}
  ],
  "check_report": {
    "summary": {"total": 0, "pass": 0, "fail": 0, "warn": 0, "na": 0},
    "checks": [{"id": "", "name": "", "status": "pass|fail|warn|na", "detail": ""}],
    "issues": [{"severity": "error|warn|info", "check_id": "", "description": "", "fix": ""}]
  },
  "provenance": [
    {"element": "series-0", "kind": "data_series", "evidence_id": "ev_001",
     "source_ref": "sample.txt", "mapping": "polyline", "confirmed": true}
  ],
  "evidence_map": [
    {"id": "ev_001", "claim": "...", "source_ref": "sample.txt",
     "locator": {"file": "sample.txt", "line": 12}, "quote": "逐字原文",
     "status": "confirmed|inferred|pending_human|conflict|not_reported", "maps_to": ["series-0"]}
  ],
  "sources": [{"ref": "sample.txt", "path": "/input/sample.txt", "locator": "whole",
               "used_for": "衍射曲线"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与自查规则见 `references/xrd-check-rules.md` 与
`references/contract-checklist.md`。数组为空时必须在对应字段或 `uncertainty` 说明
原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 检查 | 3–7 min | ≤20 | 材料 → 解析数据 + 逐项自查 → check_report.json + figure_spec.json |
| 2 修复成图 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

步骤（脚本均从 Skill 根目录用相对路径调用，缺参有默认值）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   空输入/坏 JSON 也先写 `partial` 骨架，不崩溃。
2. **发现与解析**：`python scripts/main.py inspect ...` 扫描材料、解析 XRD 数据与既有
   SVG 文本，写 `/app/work/input_report.json`；超大文件(>2MB)跳过并记录。
3. **逐项自查**：`python scripts/main.py check ...` 生成 `/app/work/check_report.json`
   （坐标轴/单位/峰位/卡片/图例/数据一致性）与 `/app/work/figure_spec.json`。
   随后读实际材料，补 evidence_map（每条 locator + 逐字 quote），把标准卡片峰表
   写入 spec 的 `reference_cards`。
4. **修复重绘**：改 spec 后 `python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`；
   再 `python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --check /app/work/check_report.json --spec /app/work/figure_spec.json --work /app/work`，
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
   逐条过 §5 清单，修复不一致，补 limits，置 status。

兜底：`python scripts/main.py run ...` 一次性走完 scaffold→inspect→check→render→
export→merge→validate，保证无模型判断时也能产出完整合法结果。

## 5. 证据溯源规范（本包侧重点）

- `evidence_map` 每条必须含 `locator`（file/page/line/anchor）与 `quote`（逐字原文），
  缺任一 validate 报错。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`，图元与证据可机器复核；`basis="ocr"` 时 sources 标需人工复核。
- 冲突信息不隐藏；不虚构物相名、2θ、强度、单位、卡片号、DOI；缺失写
  `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→自查→修复→导出」，不是套模板插画
- [ ] 每个 2θ、强度、物相、hkl、单位与来源一致（峰值不虚标、单位不缺、卡片号不张冠李戴）
- [ ] 图中不出现材料中不存在的物相名/2θ/强度/单位
- [ ] 图例项、颜色、峰位竖线与标准卡片分类逐项一致
- [ ] 覆盖曲线、坐标轴、单位、峰位标注、卡片竖线、图例、子图编号等必要元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**使用增益（25）**
- [ ] 数据改动后能重绘（改 figure_spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画（分层 group + editable text）
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 文本/数据→自查清单的抽取方法可说明（列自动识别 + 峰检测 + 标签检查）
- [ ] 数据表驱动峰位竖线重绘（reference_cards 与实测数据同源核对）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（确定性布局，无随机种子问题）
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 空输入 → 写 `partial`/`insufficient_evidence` 结果，uncertainty 说明缺口。
- 坏 JSON / 坏编码 → 捕获并记 errors/degradations，继续处理其余材料。
- 超大文件 → 单文件 >2MB 跳过并记 degradation，不读入内存。
- 缺文本层 → pdftoppm/OCR，sources 标「OCR 识别，需人工复核」。
- 缺渲染器 → 保留 SVG，export_files 记 failed+reason，status=partial，不伪造 PNG/PDF。
- 缺字体 → 用系统字族并记录；无法嵌入则 font_check="none" 并写 uncertainty。
- 材料缺失或矛盾 → 写 uncertainty；不确定的物相/峰位不画或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本（仅标准库，外部渲染器经 subprocess 调用）

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py inspect --input /input --out /app/output --work /app/work`
- `python scripts/main.py check --input /input --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --check <check.json> --spec <spec.json> --work <dir>`
- `python scripts/main.py run ...`（确定性兜底全流程）
- `python scripts/selftest.py`（自检，退出码 0）

本版强化方向：**鲁棒性**——空输入、坏 JSON、坏编码、缺参数、超大文件、缺渲染器
全部优雅降级不崩溃；任何未预期异常由 main.py 顶层兜底，返回诚实退出码而非堆栈。
