---
name: curve-recovery
description: 科研曲线图数据恢复与可编辑重绘（graphics-09）：从 PNG/JPEG 曲线图片校准坐标轴、按系列色提取数据点，确定性渲染分层可编辑 SVG 并导出 PNG/PDF/CSV，逐点溯源到像素与刻度。适用于折线/散点/多系列/对数轴曲线的数字化重绘；不用于统计建模、参数拟合或论文正文写作。
version: 1.0.0
---

# 科研绘图·曲线图片的数据恢复与可编辑重绘（curve-recovery）

## 1. 角色与何时使用

把一张**曲线图片**（折线/散点/多系列/对数轴）恢复为**可复核的数据点 + 可编辑重绘图稿**：
读图校准坐标轴 → 按系列颜色提取像素 → 落成曲线模型 → 确定性渲染分层 SVG → 导出真实 PNG/PDF/CSV。

判定成功看四点可检验标准：① 每个恢复数据点都能指回源图像素坐标与刻度原文；② 图例颜色、坐标轴刻度、单位与源图逐项一致；③ 交付物同时含可编辑源（SVG）与真实导出件（PNG/PDF）及数据文件（CSV）；④ 同一输入两次运行产物字节一致（确定性）。

不适用：统计数值计算与拟合选型、海报美化、论文正文与文献综述。图中读不出的数值/刻度/颜色**不得脑补**，一律写缺口。

## 2. 输入契约

运行时原始输入固定为 `/input/`：`case.json`（含 `case_id`、`task_instruction`、`output_contract`、材料路径）、`task.md`、曲线图片（PNG/JPEG/PDF）。工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

**必须先读实际文件，禁止仅凭文件名/领域标签脑补轴名、单位、刻度、系列色。** PNG 用脚本纯标准库解码；JPEG/PDF 用平台工具（Pillow/pdftoppm）转 PNG 后同流程处理，并在 `exceptions` 注明识别来源。

## 3. 输出契约

必须产出 `/app/output/result.json`：以 `case.json` 的 `output_contract` 为准**逐键回填全部字段**（缺键补 `null`/`[]`，不改名、不删未知键），并增补信封字段：

```json
{
  "case_id": "原样回填",
  "status": "complete|partial|insufficient_evidence|input_error",
  "editable_source": {"path": "curve.svg", "format": "svg", "editable": true,
                      "layers": ["..."], "text_count": 0, "sha256": "..."},
  "export_artifact": {"png": {...}, "pdf": {...}, "csv": {...}},
  "content_map": [{"kind": "data_point|series|axis|legend", "id": "与 SVG id 一致",
                   "source": {"source_id": "...", "locator": "px(233,118)", "quote": "..."}}],
  "compliance_checks": [{"id": "...", "required": "...", "measured": "...", "verdict": "pass|fail"}],
  "exceptions": [{"item": "...", "reason": "...", "impact": "..."}],
  "recovered_data": {"axes": {...}, "series": [{"id": "...", "points": [...]}]},
  "provenance": [], "evidence_map": [],
  "sources": [], "uncertainty": [], "pending_human": [],
  "change_log": [{"time": "ISO8601", "action": "...", "detail": "..."}],
  "errors": [], "degradations": [], "runtime": {"started_at": "..."},
  "content_sha256": "确定性内容哈希"
}
```

`build` 固定产出：`curve.svg`、`curve.png`、`curve.pdf`、`recovered_data.csv`、`curve_model.json`、`report.md`、`result.json`。字段语义与曲线模型 schema 见 `references/contract_notes.md`。空数组必须说明原因，不得静默省略。

## 4. 曲线恢复方法论（本包核心）

中间表示是 `/app/work/curve_model.json`，是 SVG/PNG/PDF/CSV/溯源表的**唯一数据源**：

```json
{
  "title": "...", "source_image": "plot.png",
  "axes": {
    "x": {"label": "浓度", "unit": "mM", "scale": "linear", "range": [0, 100],
          "ticks": [0, 20, 40, 60, 80, 100],
          "calibration": [{"data": 0, "pixel": [70, 520]}, {"data": 100, "pixel": [730, 520]}]},
    "y": {"label": "响应", "unit": "a.u.", "scale": "linear", "range": [0, 1],
          "calibration": [{"data": 0, "pixel": [70, 520]}, {"data": 1, "pixel": [70, 90]}]}
  },
  "series": [{"id": "s1", "label": "实验组", "color": "#1f77b4",
              "source": {"source_id": "S1", "locator": "px(312,220)", "quote": "stroke #1f77b4"},
              "points": [{"x": 10.2, "y": 0.31, "pixel": [233, 408],
                          "source": {"source_id": "S1", "locator": "px(233,408)",
                                     "quote": "#1f77b4", "basis": "pixel"}}]}],
  "legend": [{"id": "s1", "label": "实验组", "color": "#1f77b4"}]
}
```

流程：① 读刻度文字定 `calibration`（每轴 ≥2 点，data↔pixel 映射）；② 用 `probe` 按系列色提取像素，去网格/图例干扰后写 `points`（pixel 记录原始像素）；③ 每个点写 `source{locator,quote}`，`quote` 为像素色或刻度逐字原文；④ `check` 机械校验校准单调性/数值有限性/溯源完整性；⑤ `build` 渲染。

**溯源规范**：图元与证据通过 `data-evidence-id` 互指；`locator` 用 `px(x,y)`（像素）或 `calib(axis,data→pixel)`（校准）；`quote` 用逐字刻度文本或逐字像素色；`basis` 标 `pixel`/`ocr`/`text`。OCR 读数标「OCR，需人工复核」；冲突与缺失写 `uncertainty`，不隐藏、不编造。

## 5. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。** 任何阶段都不等收尾才写文件。

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → `init`+`survey`（partial result.json + index + 模型骨架） |
| 1 取点 | 3–7 min | ≤20 | 实际图片 → `show`/`probe` 读图校准取点 → `curve_model.json` + `check` |
| 2 成图 | 7–12 min | ≤20 | `curve_model.json` → `build` → SVG/PNG/PDF/CSV + `selfcheck` |
| 3 复核 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 `result.json`（status 诚实） |

命令（脚本均从 Skill 根目录用相对路径调用，先 `cd /skills/weekly-skill`）：

```bash
python scripts/main.py init     # 落盘 partial result.json + index + 模型骨架（必须最先执行）
python scripts/main.py survey   # 材料清单 + 工具探测（numpy/matplotlib/pdftoppm 可用性）
python scripts/main.py show     # 打印带 locator 的文本材料；图像给 PNG 信息
python scripts/main.py probe --image plot.png --color '#1f77b4' --tolerance 30
#   ↑ 按系列色提取曲线像素；读刻度文字后手写 /app/work/curve_model.json
python scripts/main.py check    # 机械校验曲线模型（FAIL=0 再 build）
python scripts/main.py build    # 确定性渲染 + result.json
python scripts/main.py selfcheck  # 复检产物 + re-render 字节比对（确定性证明）
```

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「图片→校准取点→重绘导出」，不是套模板占位图
- [ ] 每条曲线/每个点/每轴校准都能指回源图像素坐标与刻度原文（locator+quote）
- [ ] 图中不出现源图没有的轴名/单位/刻度/系列色/数据点
- [ ] 图例颜色与 series 颜色、图例项数与系列数逐项一致
- [ ] 轴范围、刻度、线性/对数刻度与源图一致（校准单调性校验通过）
- [ ] SVG 有 `<text>` 可编辑文字、`<g id="layer-*">` 分层、id 与 content_map 一一对应

**使用增益（25）**
- [ ] 改 `curve_model.json` 重跑 `build` 即重绘，无需改渲染代码
- [ ] `recovered_data.csv` 可直接复算/重绘；SVG 文字可编辑
- [ ] `change_log` 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 校准→取点→重绘方法可说明（§4）；`probe` 提供机械取色支持
- [ ] PNG 解码/取色/渲染全部纯标准库，无第三方依赖
- [ ] `selfcheck` 真实运行 re-render 字节比对

**可靠体验（10）**
- [ ] 前 3 分钟已落盘 partial `result.json`；空输入/坏 JSON 也退出码 0 并落合法结果
- [ ] 同一输入两次 `build` 的 SVG/PNG/PDF/CSV 字节一致（selftest 验证）
- [ ] 缺文本层/缺字体/导出失败时如实写 `exceptions`，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界、维护信息齐全
- [ ] 曲线模型 schema、配色/图层/导出预设可复用
- [ ] 沉淀可分享的案例经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 确定性保证（本版侧重点）

- 渲染为 `curve_model.json` 的**纯函数**：不读时钟、不取随机数、坐标统一 3 位小数、JSON 键排序、点按 x 升序排序。
- `result.json` 的 `content_sha256` 对「确定性内容」取哈希（排除 `runtime`/`change_log` 时间戳）；`selfcheck` 从同一模型重新渲染并与已交付文件逐字节比对，证明可复现。
- `scripts/selftest.py` 覆盖 happy-path、空输入、坏 JSON、连续两次 build 字节一致性四类场景。

## 8. 降级与诚实标注

- JPEG/PDF → 平台工具转 PNG 后同流程；PNG 低 bit_depth/隔行 → 用平台工具解码并标 OCR/工具来源。
- PNG 无文字层 → `probe` 取色 + 手工读刻度；PNG 导出件为光栅预览（无文字层），`exceptions` 注明。
- 无渲染工具 → 脚本纯标准库兜底出 SVG/PNG/PDF；PDF 文本仅 ASCII，非 ASCII 标签省略并注明。
- 材料缺失/矛盾/读不出 → `uncertainty`；不确定点不画或标「推测」，绝不编造刻度/单位/数据。
- 所有 limitations 写入 `exceptions`/`change_log`，不得在 `result.json` 冒充完成；不伪造评测分数与运行结果。

## 9. 参考文件

- `references/contract_notes.md`：result.json 字段级契约、曲线模型 schema、评分映射与维护说明。
- `references/digitization.md`：校准/取点/去干扰的可执行细则、像素证据规范与确定性实现要点。
