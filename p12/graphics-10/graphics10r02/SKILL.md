---
name: sci-export-checker
description: 科研图稿的规范导出与文件检查。从 /input 发现图稿源文件（SVG/PDF/PNG/JPEG/EPS/TIFF 或绘图脚本），按 case.json 的 output_contract 与期刊参数导出 PDF/PNG/SVG 等交付件，用 Python 标准库逐字节检查尺寸、DPI、色彩空间、字体嵌入与文件完整性，并写回带证据溯源与阶段预算账本的 result.json。适用于投稿前规范导出与格式预检；不做统计计算、不生成科学内容、不美化海报。
version: 2.0.0
---

# 科研图稿规范导出与文件检查（sci-export-checker）

## 1. 角色与适用场景

负责「已生成图稿 → 规范导出件 → 逐项文件检查 → 可复核 result.json」的最后一段链路。输入是一张或多张已画好的图（矢量或位图）或能跑出图的脚本；输出是符合期刊参数的导出件（PDF/PNG/SVG/EPS/TIFF）与一份机器可复核的检查报告。

判定成功只看三个可检验标准：① 每个交付件真实存在、可打开、参数与 case 要求逐项一致；② 每个检查结论都能追溯到检查代码的实际读数或来源片段（locator + 逐字 quote）；③ result.json 含 case_id 与 output_contract 全部字段，状态诚实、不编造。

不适用：从零绘制机制图/流程图（属绘图类 Skill）、统计计算与统计方法选择、海报美化、论文正文写作。本 Skill 只做「导出与检查」，不擅自改写科学内容。

## 2. 输入契约

运行时固定输入为 `/input/case.json` 与 `/input/task.md`。材料文件由 case.json 指定路径，或直接放在 `/input/`。**先读实际文件再动手**：不凭文件名猜格式、不凭扩展名猜参数，每种格式用字节级解析确认，解析不到的如实标注来源。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 result.json）。

case.json 可能含 `output_contract`（键名不定）与期刊导出参数（宽度 mm、DPI、色彩空间、格式清单、字号下限等）。所有给定参数都是检查的「目标值」，缺失时采用本包默认值（见 `references/export-checklists.md` §2），并在 uncertainty 中说明。

## 3. 输出契约

必须产出 `/app/output/result.json`，结构 = **case.json.output_contract 的全部字段原样回填**（缺值给 `null`/`[]`，不改名、不删未知键）+ 本包统一增补字段。顶层字段语义与图面/证据规范见 `references/contract.md`。核心增补字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg", "sha256": ""}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600,
    "height_px": 1000, "dpi": 300, "color_space": "RGB",
    "font_check": "rasterized|embedded|none", "tool": "rsvg-convert", "note": ""}],
  "file_checks": [{"file": "figure.png", "format": "png",
    "readings": {"width_px": 1600, "height_px": 1000, "dpi": 300,
      "color_space": "RGB", "color_type": 2},
    "targets": {"dpi_min": 300, "color_space": "RGB"}, "issues": [], "passed": true}],
  "provenance": [{"element": "figure.png", "kind": "export",
    "evidence_id": "ev_001", "source_ref": "figure.svg",
    "mapping": "rsvg-convert -d 300 -p 300", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "parameter",
    "claim": "PNG 实际分辨率 300 dpi", "source_ref": "figure.png",
    "locator": {"anchor": "pHYs chunk"}, "quote": "pixels_per_meter=11811",
    "status": "confirmed", "basis": "binary_parse", "maps_to": ["figure.png"]}],
  "sources": [{"ref": "figure.svg", "path": "/input/figure.svg", "used_for": "导出源"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [], "budget": {"started_at": "ISO8601", "deadline_s": 900,
    "request_limit": 64, "phases": []},
  "runtime": {"started_at": "ISO8601", "case_keys": [], "tool_versions": {}}
}
```

各数组为空时必须在对应字段或 `uncertainty` 中写明原因，不得静默省略。

## 4. 执行流程与时间预算（本包侧重点）

总预算 **900 秒、64 次模型请求**，拆成四阶段；**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进**。每阶段结束时刷新 `/app/work/budget.json` 账本，下一阶段开始前先读账本判断「继续 / 冻结 / 收尾」：超过阶段截止时刻即停止该阶段的新探索，冻结当前最优产物并进入收尾，绝不无限返工。

| 阶段 | 截止 | 请求预算 | 输入 → 输出 | 落盘物 |
|-|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → 目标参数 + partial result.json | result.json(partial) + budget.json |
| 1 盘点 | 3–6 min | ≤14 | 实际材料 → 源文件清单、字节级读数、目标核对表 | inventory.json + evidence_map 增量 |
| 2 导出 | 6–11 min | ≤22 | 源文件 → PDF/PNG/SVG/EPS/TIFF → 逐项检查 | 导出件 + check_report.json |
| 3 收尾 | 11–15 min | ≤20 | 全部产物 → 修复 → 终版 result.json(status) | 终版 result.json |

执行步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架（0–3 min）**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。写 partial 骨架与 budget.json；即使读不到输入也要留下合法 partial 结果，不抛异常。
2. **盘点材料（3–6 min）**：`python -B scripts/main.py inventory --input /input --out /app/output --work /app/work`。发现源文件、解析格式与参数、抽取可读文本摘要，写 `inventory.json`；每项关键参数写 evidence_map（locator + quote）。
3. **导出与检查（6–11 min）**：`python -B scripts/main.py export --input /input --out /app/output --work /app/work` 生成导出件，`python -B scripts/main.py check --out /app/output --work /app/work` 逐项检查并写 `check_report.json`。
4. **收尾（11–15 min）**：`python -B scripts/main.py finalize --input /input --out /app/output --work /app/work` 合并 evidence/provenance/file_checks，置 status；再 `python -B scripts/main.py validate --result /app/output/result.json --out /app/output`。
5. **自检**：提交前在包根目录运行 `python -B scripts/selftest.py`，退出码 0 为通过。

若 case 提供的是绘图脚本而非成品图：阶段 1 先 `python -B scripts/main.py run-script --input /input --work /app/work` 复现图稿（只运行、不改脚本），再进入导出；脚本跑不出来则保留原脚本并写 errors/degradations，不伪造图。

## 5. 文件检查规范（S06 核心）

每个导出件按「格式可打开 → 尺寸 → DPI → 色彩空间 → 字体/文本 → 内容非空」顺序检查，逐项记 `readings`（实际读数）与 `targets`（case 给定或默认值）。读数全部来自标准库字节解析（PNG 的 IHDR/pHYs/sRGB/iCCP，PDF 的 MediaBox/BaseFont/FontFile，JPEG 的 SOF/JFIF，TIFF 的 IFD，SVG 的 XML 属性），不依赖猜测。可用时优先调用 `pdffonts`/`pdfinfo`/`mutool` 复核并记录工具与版本。默认目标与逐格式检查项见 `references/export-checklists.md`；case 给定值优先于默认值。

## 6. 证据溯源规范

每个关键结论/数值/检查读数都写成 evidence_map 一条，含 `locator`（结构化定位）与 `quote`（逐字或逐字节原文）；缺任一者，validate 直接报错。`status` 五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、`pending_human`（需人工）、`conflict`（两来源不一致，都记录）、`not_reported`（材料未记载）。检查类结论的 locator 用 `{anchor: "PNG pHYs chunk"}` 这类结构化定位，quote 写实际读到的字节/字段值。冲突不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 7. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「源图稿 → 导出 → 逐项检查」，产物真实存在、可打开
- [ ] 每个导出件的尺寸/DPI/色彩空间/字体检查与 case 目标逐项一致
- [ ] 不出现材料中不存在的格式、参数或工具名；缺工具如实标注
- [ ] file_checks 的 readings 与实际字节读数一致，可独立复核
- [ ] 覆盖源清单、导出记录、检查读数、目标值、单位等必要字段
- [ ] provenance/evidence_map 每条都能定位到来源

**使用增益（25）**
- [ ] 改 case 参数后能重跑 export+check 得到新读数
- [ ] 导出件与检查报告同源（readings 来自文件本身，非手写）
- [ ] change_log 如实记录每轮改动与返工次数

**创新增益（15）**
- [ ] 字节级文件解析方法可说明（§5 + references/export-checklists.md）
- [ ] 阶段预算账本（budget.json）真实驱动「继续/冻结/收尾」决策
- [ ] validate 真实运行，能拦截缺字段/缺证据

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次导出与检查
- [ ] 重复运行稳定产出（固定检查顺序、确定性解析）
- [ ] 空目录/坏 JSON/缺渲染器时如实降级，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 检查规则/默认参数/导出预设可复用
- [ ] 沉淀可分享的检查方法与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 8. 降级与诚实标注

- 缺渲染器（rsvg-convert/inkscape/cairosvg/ImageMagick 均无）→ 保留可编辑 SVG 源文件，export_files 记 `failed` + 原因，status=partial，不伪造 PNG/PDF。
- 缺字体信息/无法判定嵌入 → font_check=`none`，写 uncertainty 与 pdffonts 复核建议。
- 位图源分辨率不足 → 不强行放大冒充高 DPI，读原始像素数，issues 记「upscaled_not_possible」。
- 材料缺失/矛盾 → 写 uncertainty；不确定的检查结论标「推测」或不写，绝不编造工具版本与读数。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；不伪造评测分数与运行结果。

## 9. 脚本

平台把 Skill 挂载在 `/skills/weekly-skill`；从该根目录用相对路径调用（如
`python -B scripts/main.py ...`），全部只用 Python 标准库（外部渲染器/解析器经
subprocess 调用并记录工具与版本）：

- `python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py inventory --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py run-script --input /input --work /app/work`
- `python -B scripts/main.py export --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py check --out /app/output --work /app/work`
- `python -B scripts/main.py finalize --input /input --out /app/output --work /app/work`
- `python -B scripts/main.py validate --result /app/output/result.json --out /app/output`
- `python -B scripts/main.py budget --work /app/work`
- `python -B scripts/selftest.py`

实现见 `scripts/main.py`（薄调度）与 `scripts/core_impl.py`（实现）。文件检查规则见 `references/export-checklists.md`，契约与证据语义见 `references/contract.md`。
