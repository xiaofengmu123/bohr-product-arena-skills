---
name: fluorescence-microscopy-panel
description: 从荧光显微图像与元数据（case.json / OME-TIFF / 表格）抽取通道、像素尺寸与面板关系，构建可复核的中间表示（plan.json + figure_model.json），生成分层可编辑 SVG 并绘制显示比例正确的比例尺，导出 PDF/PNG 并完成期刊参数自检。核心强化点是中间表示与可复核：渲染只是 figure_model.json 的纯函数，比例尺换算公式与证据 locator/quote 全部落盘。适用于荧光显微组图、多通道面板与比例尺任务；不用于统计数值计算、海报美化或论文正文写作。
version: 1.0.0
---

# 荧光显微组图与比例尺（fluorescence-microscopy-panel）

## 1. 角色与适用场景

负责「荧光图像 + 元数据 → 可编辑图稿 → 合规导出件」的完整链路。适用于荧光显微组图、
多通道面板排版、比例尺绘制与图表导出。不适用于统计数值计算、海报美化、论文正文写作。

判定成功不看美观，只看四点可检验标准：① 每个面板、通道、比例尺都能追溯到材料中的
逐字片段；② 比例尺物理长度与像素尺寸、显示缩放一致，换算公式可复核；③ 图例与
通道同源，改数据后可重绘；④ 交付物同时含可编辑源文件与可打开的导出件。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`，以及可能存在的
  像素尺寸/物镜倍率/通道等元数据。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（PNG/JPEG/TIFF/表格/Markdown）由 case.json 或目录扫描指定，通常在 `/input/`
下。**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补通道、像素尺寸或单位。**
TIFF 只读头部与 OME-XML（宽高、分辨率、`PhysicalSizeX`），不解码像素。工作目录
`/app/work/`，最终产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`，含 `case_id` 与题目 `output_contract` 全部字段，
并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1100,
     "dpi": null, "font_check": "bitmap-fallback|rasterized", "tool": "", "note": ""}
  ],
  "provenance": [{"element": "panel_A", "kind": "panel", "evidence_id": "ev_001",
                  "source_ref": "", "mapping": "", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "scale|channel|panel", "claim": "",
                    "source_ref": "", "locator": "", "quote": "", "status": "confirmed",
                    "basis": "text|file", "maps_to": [], "notes": ""}],
  "sources": [], "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [], "runtime": {"started_at": "", "case_keys": []},
  "intermediate_artifacts": {"plan": "/app/work/plan.json",
                             "figure_model": "/app/work/figure_model.json"}
}
```

字段语义与比例尺换算见 `references/figure-model.md`。`output_contract` 的键必须
**原样回填**：不改名、不删未知键，缺值给 `null`/`[]`。各数组为空时必须在对应字段或
`uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取建模 | 3–7 min | ≤20 | 实际材料 → plan.json + figure_model.json + evidence_map.json |
| 2 成图导出 | 7–12 min | ≤20 | figure_model.json → figure.svg → PDF/PNG → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

脚本均从 Skill 根目录用相对路径调用，只用 Python 标准库：

```bash
python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work  # 先落 partial 骨架
python -B scripts/main.py extract  --input /input --out /app/output --work /app/work  # 探测材料+抽取事实
python -B scripts/main.py plan     --input /input --out /app/output --work /app/work  # 写 plan.json
python -B scripts/main.py model    --input /input --out /app/output --work /app/work  # 写 figure_model.json
python -B scripts/main.py render   --spec /app/work/figure_model.json --svg /app/output/figure.svg
python -B scripts/main.py export   --svg /app/output/figure.svg --out /app/output --work /app/work
python -B scripts/main.py merge    --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_model.json --work /app/work
python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output
python -B scripts/main.py run      --input /input --out /app/output --work /app/work  # 端到端
```

`run` 子命令端到端执行上述链路。缺参数/未知参数有默认值；重复运行结果一致（无随机）。

## 5. 中间表示与可复核（本版侧重点）

任何材料都不直接画图，先解析成两份结构化中间产物（规范见
`references/figure-model.md`）：

- `plan.json`：执行计划与决策（读到了什么、将产出什么、预算与阶段）。
- `figure_model.json`：render-ready 图形模型，坐标全部落定，渲染是其纯函数。

比例尺换算显式写入模型：`length_px = round(length_um / pixel_size_um * display_scale)`，
其中 `display_scale = min(panel_w/src_w, panel_h/src_h)`。**像素尺寸未知时
`computed=false`，绝不臆造长度**，标 `not_reported` 并写入 `uncertainty`。

每个关键结论/数值/图元都必须能指回材料逐字片段：`evidence_map` 每条含 `locator`
（结构化定位）与 `quote`（逐字原文）；`status` 五态：`confirmed / inferred /
pending_human / conflict / not_reported`。渲染器把 `evidence_id`/`source_ref` 写成
SVG 的 `data-evidence-id`/`data-source-ref`，机器可复核；冲突不隐藏；不虚构引用、
DOI、数值，缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选）

**实际效果**：□ 材料→模型→导出走通 □ 面板/通道/方向与来源一致 □ 比例尺长度与
像素尺寸、显示缩放匹配且公式落盘 □ 不出现材料外的基因名/通道/单位 □ 图例与通道同源、
配色逐项对应 □ provenance/evidence_map 每条可定位复核

**使用增益**：□ 改 figure_model 重跑 render 即重绘 □ SVG 分层可编辑、改文字不整张重画
□ change_log 如实记录人工修改量

**创新增益**：□ 文字→结构化事实→中间表示的抽取方法可说明 □ 数据驱动图例重绘
□ validate 真实运行

**可靠体验**：□ 按本文件可独立出图 □ 重复运行稳定、异常可识别 □ 缺数据/缺软件如实标注

**生态贡献**：□ 说明/依赖/路径/边界齐全 □ 配色表/比例尺候选集/导出预设可复用
□ 沉淀可分享经验（不预写正式答案、不伪造评测分数）

完整清单见 `references/contract-checklist.md`。交付前运行
`python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺像素尺寸 → 不画比例尺，`uncertainty` 标 `not_reported`，绝不编造长度。
- 缺 PDF 文本层（非本任务主路径）→ 如实标注；TIFF 无 OME-XML → 像素尺寸标未知。
- 缺外部光栅器 → PNG 用内置标准库位图降级（面板/比例尺真实绘制，文字 5×7 位图，
  非 ASCII 转写），并在 export_files.note 声明。
- 缺字体/非 ASCII → PDF 用 Helvetica、µ 转写 `um` 并声明；SVG 保留完整 Unicode。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 `failed`+原因，status=partial。
- 材料缺失或矛盾 → 写 `uncertainty`；不确定的实体不画或标「推测」，不编造。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 文件与边界

```text
SKILL.md                          本文件
scripts/main.py                   薄调度层（子命令 scaffold/extract/plan/model/render/export/merge/validate/run）
scripts/core_impl.py              实现层（发现/探测/建模/渲染/导出/校验，仅标准库）
scripts/selftest.py               自检（demo 端到端 + 空输入 + 坏 JSON，退出码 0）
references/figure-model.md        中间表示与比例尺规范
references/contract-checklist.md  交付自检清单
```

边界：一个 Skill 只解决「荧光显微组图与比例尺」这一类任务；没有真实材料时输出
「材料不足」而不是示例填充；不预写正式答案。渲染后端只依赖标准库，外部工具仅作可选
增强，缺失即降级。
