---
name: sci-microscopy-panel
description: 从荧光显微图像与像素尺寸元数据生成并编辑可溯源、确定性的分层 SVG 组图，正确推导比例尺，并完成 PNG/PDF 导出与期刊参数自检。本包侧重点为自检与确定性：内置 selftest.py 与可勾选清单，保证同一输入两次运行产出逐字节一致。适用于荧光显微组图、通道拼板、比例尺标注；不用于统计数值计算、海报美化或论文正文写作。
version: 1.0.0
---

# 荧光显微组图与比例尺（sci-microscopy-panel）

## 1. 角色与何时使用

负责「显微图像 + 像素尺寸 → 可编辑组图 → 合规导出件」的完整链路：发现并解析
图像元数据（PNG pHYs / TIFF XResolution / OME-TIFF PhysicalSizeX），按组图语法
排版 panel，依据像素尺寸推导比例尺，交付分层可编辑 SVG 与可打开使用的
PNG/PDF 导出件。

适用：荧光显微组图、多通道拼板、merge/overlay 组图、比例尺标注与重绘。
不适用：统计数值计算与统计方法选择、海报封面版式、艺术插画、论文正文与文献综述。

判定成功只看四点可检验标准：① 每个 panel 对应真实源图像，channel/描边色/图例
逐项一致；② 每个比例尺都能指回像素尺寸证据（locator + 逐字 quote），缺像素尺寸
时绝不绘制比例尺；③ 交付物同时含可编辑 SVG 与真实导出件；④ 同输入两次运行，
确定性内容逐字节一致。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、`output_contract`、材料路径、
  `pixel_size_um`/`pixel_size_nm`/`scale_um_per_px`、`channels`、`channel_colors`、
  `panel_labels`、`grid`、`title` 等。**键名与文件名不假设**，先扫描再解析。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（TIF/TIFF/PNG/JPG/BMP/GIF）在 `/input/` 下，由扫描发现。

**必须读实际文件与元数据，禁止仅凭文件名或领域标签脑补通道名、颜色、像素尺寸、
浓度、时间点或单位。** 像素尺寸只取三处之一：case.json 显式字段、图像内嵌校准
元数据、或 `pending_human` 显式缺失。工作目录 `/app/work/`，最终产物写
`/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：包含题目 `output_contract` 全部字段
（原样回填，不改名、不删键、缺值给 `null`/`[]`），并增补本包标准字段：

```json
{
  "case_id": "unknown（缺失时）",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "status": "ok|failed",
     "width_px": 1600, "height_px": 1000, "tool": "external-renderer", "note": ""}
  ],
  "figure_spec": {"canvas": {}, "grid": {}, "panels": []},
  "scale_bars": [{"panel": "p1", "length": 10, "unit": "µm", "pixels": 75.47,
                   "evidence_id": "ev_px_xxx"}],
  "provenance": [{"element": "p1", "kind": "panel", "evidence_id": "ev_001",
                   "source_ref": "dapi.png", "mapping": "panel id=p1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "scale", "claim": "...",
                     "source_ref": "dapi.png", "locator": {"file": "dapi.png", "tag": "pHYs"},
                     "quote": "pHYs: 7547170 pixels/meter (unit=1)", "status": "confirmed",
                     "basis": "file_metadata", "maps_to": ["p1"], "notes": ""}],
  "sources": [{"ref": "dapi.png", "path": "/input/dapi.png", "locator": "file",
               "used_for": "panel 图像与比例尺依据"}],
  "uncertainty": [{"item": "pixel_size", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": [], "content_sha256": ""}
}
```

字段语义与图面语法见 `references/contract-checklist.md` 与
`references/figure-grammar.md`。各数组为空时必须在对应字段或 `uncertainty`
说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；**前 3 分钟内必须先落盘一版
`result.json`（status=partial），之后只做增量改进，绝不推翻重来。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料元数据 → evidence_map.json + figure_spec.json + sources/uncertainty 增量 |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `partial/failed/insufficient_evidence` 骨架。
2. **抽取**：`python scripts/main.py extract ...` 发现材料、解析 PNG/TIFF/OME-TIFF
   元数据，推导像素尺寸与比例尺，写 `/app/work/extraction_report.json`、
   `evidence_map.json`、`figure_spec.json`，并把 sources/provenance/scale_bars/
   uncertainty 增量写回 result.json。
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result ... --evidence ... --spec ... --output-dir /app/output --work /app/work`，
   逐条过自检清单，修复方向/图例/比例尺不一致，补 limits，置 status。

## 5. 证据溯源规范

每个关键结论/数值/图元都必须指回材料逐字片段：

- `evidence_map` 每条含 `locator`（结构化定位：file/tag/section）与 `quote`
  （逐字原文）；缺任一者 `validate` 直接报错。
- `status` 五态：`confirmed`（quote 支持 claim）、`inferred`（推断写 notes）、
  `pending_human`（需人工）、`conflict`（两来源都记录）、`not_reported`
  （显式负向核验，如"无像素尺寸"）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`；OCR 或可疑元数据在 sources 标「需人工复核」。
- 冲突不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料 → 元数据 → 比例尺 → SVG → 导出」，非套模板插画
- [ ] 每个 panel 对应真实源图像，channel 与描边色/图例一致
- [ ] 比例尺长度/单位/像素长度与像素尺寸来源逐项可复核；无像素尺寸则不画比例尺
- [ ] 图中不出现材料中不存在的通道名/浓度/时间点/单位
- [ ] panel 字母、图例、标题、比例尺标注等必要图面元素齐全
- [ ] provenance/evidence_map 每条可定位到来源，可独立复核

**使用增益（25）**
- [ ] 改 figure_spec.json 后重跑 render 能重绘（数据驱动）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 像素尺寸→比例尺推导方法可说明（references/figure-grammar.md §2）
- [ ] 图例与 channel 查表同源，数据表驱动重绘
- [ ] validate 真实运行并拦截缺 locator/quote 的证据

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 同输入两次运行确定性内容逐字节一致（selftest.py 验证）
- [ ] 缺数据/缺字体/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 比例尺规范/配色表/布局预设/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺像素尺寸元数据 → 该 panel **不绘制比例尺**，写 uncertainty（item=pixel_size），
  绝不编造物理尺度。
- 缺图像材料 → 写 `insufficient_evidence`，列出缺口，不填充示例图。
- 缺位图/PDF 渲染器（rsvg-convert/inkscape/magick 均不可用）→ 保留 SVG 源文件，
  export_files 记 `status=failed` + reason，result.json 置 `partial`，不伪造 PNG/PDF。
- 坏 JSON / 坏编码 / 超大文件 → 捕获并记 errors/degradations，继续处理其余材料。
- 缺字体 → 记录字体替换或 `font_check` 说明并写 uncertainty。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py merge --result <result.json> --evidence <ev.json> --spec <spec.json> --output-dir <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python -B scripts/selftest.py`（自检，覆盖确定性/空输入/坏 JSON/缺像素尺寸/缺渲染器）

实现分层：`main.py` 为薄调度层，逻辑在 `core_impl.py`；确定性约定与图面语法见
`references/figure-grammar.md`，契约与清单见 `references/contract-checklist.md`。
