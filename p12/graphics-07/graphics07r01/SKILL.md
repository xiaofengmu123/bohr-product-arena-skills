---
name: fluorescence-microscopy-figure
description: 从荧光显微单通道图像与标定元数据生成带正确比例尺的组图：通道加法合并、1-2-5×10ⁿ 比例尺计算、可编辑 SVG 与像素 PNG 导出，每条结论带 locator 与逐字 quote 溯源。适用于免疫荧光/共聚焦组图；不用于统计数值计算、海报美化或论文正文。
version: 1.0.0
---

# 荧光显微组图与比例尺（fluorescence-microscopy-figure）

## 1. 角色与适用场景

把「单通道显微图像 + 标定元数据」加工成可发表、可复核的荧光组图：读入各通道
图像，按 LUT 做加法合并，用 `µm/px` 标定计算并绘制 1-2-5 序列比例尺，排出面板，
交付可编辑 SVG 与像素 PNG，并写满输出契约的 `result.json`。

适用：免疫荧光、共聚焦、多通道显微照片的组图、比例尺与通道合并；本包侧重点是
**证据溯源强化**——每条科学结论（标定值、图像尺寸、通道名、比例尺数值）都带
结构化 `locator` 与逐字 `quote`，图元通过 `data-evidence-id` 与证据互指。

不适用：统计数值计算/显著性检验、艺术插画美化、海报封面版式、论文正文写作。
判定成功不看美观，看三点：① 比例尺数值可由标定复算；② 通道/面板/图例与来源
逐项一致；③ 交付物含可编辑源文件、导出件与可复核的证据映射。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、`output_contract`、材料路径、标定、通道、布局。
- `/input/task.md`：题目总体要求与评分维度。
- 材料图像（`/input/` 下的 `*.png/*.tif/*.tiff/*.jpg`）与元数据 sidecar。

**必须先读实际文件内容，禁止仅凭文件名脑补通道名、浓度、µm/px、物镜或单位。**
`case.json` 的 `output_contract` 必须原样回填：键名不改、未知值填 `null`/`[]`。
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。

## 3. 输出契约

必须产出 `/app/output/result.json`，包含 case.json 的 `output_contract` 全部字段，
并增补：`case_id`、`status`、`primary_outputs`、`editable_source_files`、
`export_files`、`provenance`、`evidence_map`、`sources`、`uncertainty`、
`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000,
     "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
     "tool": "pure-stdlib"}
  ],
  "evidence_map": [
    {"id": "ev_calib_0", "claim_kind": "calibration",
     "claim": "µm/px 标定 = 0.25",
     "source_ref": "case.json",
     "locator": {"file": "case.json", "key_path": ["materials", "um_per_px"],
                 "anchor": "json.key"},
     "quote": "0.25",
     "status": "confirmed", "basis": "metadata", "maps_to": ["scale_bar"],
     "method": "递归查找标定键", "notes": ""}
  ],
  "sources": [{"ref": "case.json", "path": "/input/case.json", "locator": "json",
               "used_for": "输出契约/标定/通道"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "scaffold", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与证据五态见 `references/contract-checklist.md`；比例尺与 LUT 规则见
`references/scale-bar-spec.md`。数组为空必须在 `uncertainty` 说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json + 来源/不确定性增量 |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → figure.png → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取**：`python scripts/main.py extract --input /input --out /app/output --work /app/work`。
   发现材料、解析标定/通道、读图像头，写 `/app/work/extraction_report.json`、
   `/app/work/evidence_map.json`（locator + 逐字 quote）与 `/app/work/figure_spec.json`，
   并把来源写回 result.json 的 provenance/sources。**随后读实际 case.json 与抽取报告，
   逐条核对标定键路径、通道名、图像路径；发现歧义手工修正 figure_spec.json。**
3. **生成源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg --png /app/output/figure.png`。
4. **导出**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`（探测 rsvg-convert/inkscape 等；缺工具如实降级）。
5. **合并收尾**：`python scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --work /app/work`，
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`，
   逐条过 §6 清单，修复通道/标尺/图例不一致，补 limitations，置 status。

## 5. 证据溯源规范（本包侧重点）

- `evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文）；
  缺任一者，`validate` 直接报错。`locator` 支持 JSON 键路径、图像头 tag、文本节。
- 状态五态：`confirmed`（quote 支持 claim）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、
  `not_reported`（材料未记载，用于显式负向核验「无标定/无浓度/无时间点」）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`，图元与证据可机器复核；`basis="ocr"` 时 sources 标「OCR，需人工复核」。
- 每个派生量（如比例尺）在 `method` 里写清公式与取整规则，使计算可复现。
- 冲突不隐藏；不虚构引用、DOI、数值；缺失写 `pending_human` 或 `not_reported`。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果**
- [ ] 走通「材料→组图→导出」，非套模板插画
- [ ] 每个通道、面板、合并方向、比例尺与来源一致（通道不串色、标尺数值正确）
- [ ] 图中不出现材料中不存在的通道名/浓度/时间点/单位
- [ ] 图例、LUT、标尺与 case.json 标定逐项一致
- [ ] 覆盖面板字母、标尺、单位、图例等必要图面元素
- [ ] evidence_map 每条都能定位到来源，可独立复核

**使用增益**
- [ ] 改标定/通道后能重绘（改 figure_spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录修改量与返工轮次

**创新增益**
- [ ] 图像→通道/标定的抽取方法可说明（evidence_map 的 `method`）
- [ ] 图例与面板同源（legend 与 panels 共用 LUT）
- [ ] 导出前 `validate` 真实运行

**可靠体验**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺标定/缺字体/导出失败时如实标注，不编造

**生态贡献**
- [ ] 说明、依赖、路径、边界、维护信息齐全
- [ ] 比例尺规范/通道 LUT/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺 µm/px 标定 → 不画比例尺，evidence 标 `not_reported`，uncertainty 写明。
- 缺通道名/颜色 → 用文件名推断并标 `inferred`；无法确认的颜色用白色并记 uncertainty。
- JPEG/BMP/压缩 TIFF 无法纯标准库解码像素 → 只读尺寸，`degradations` 标注需 PIL/ImageMagick。
- 缺字体/外部 SVG 渲染器 → 保留 SVG 源文件与纯标准库 PNG（内嵌 5×7 位图字体），
  export_files 记 `failed`+reason，`status=partial`，不伪造 PDF/高精度 PNG。
- 材料缺失或矛盾 → 写 uncertainty；不确定的通道/标尺不画或标「推测」，绝不编造
  通道名/浓度/时间点/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 探测调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec <spec.json> --svg <out.svg> --png <out.png>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python scripts/main.py merge --result <result.json> --evidence <evidence_map.json> --spec <spec.json> --work <dir>`
- `python -B scripts/selftest.py`

规则细节见 `references/scale-bar-spec.md` 与 `references/contract-checklist.md`。
