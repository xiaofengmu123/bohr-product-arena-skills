---
name: sci-fluorescence-panel
description: 从荧光显微图像与材料元数据（case.json/task.md、PNG/TIFF/JPEG、JSON·CSV·YAML·TXT）抽取像素尺寸、比例尺长度、通道与面板标签，按真实物理尺寸计算比例尺，生成并导出分层可编辑的荧光显微组图 SVG，并完成 PNG/PDF 导出与契约自检。核心强化点：比例尺只依据材料逐字数值计算，绝不编造；空输入、坏 JSON、缺参数、超大文件均优雅降级不崩溃。适用于荧光显微组图、免疫荧光拼图、共聚焦面板图与比例尺编辑；不用于统计数值计算、艺术插画或论文正文写作。
version: 1.0.0
---

# 荧光显微组图与比例尺（sci-fluorescence-panel）

## 1. 角色与适用场景

负责「显微图像 + 材料元数据 → 可编辑组图 → 合规导出件」完整链路：发现并读取
实际图像与元数据，抽取像素尺寸、比例尺长度、通道与面板标签，计算真实物理比例尺，
按固定网格布局渲染分层 SVG，导出 PNG/PDF，并把每条数值写回可复核的
`evidence_map`。判定成功不看美观，只看三点可检验标准：① 每条比例尺数值都能
追溯到材料逐字片段；② 比例尺 `px = µm / (µm/px)` 成立且单位正确；③ 交付物同时
含可编辑 SVG、合规导出件与诚实完整的 `result.json`。

不适用：统计数值计算与统计方法选择、海报版式美化、艺术插画、论文正文与文献综述。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`（可能缺失）。
- `/input/task.md`：题目总体要求与评分维度。
- 材料文件（显微图像、元数据表）由 `case.json` 指定路径，通常在 `/input/` 下。

**必须先读实际文件内容**，禁止仅凭文件名或领域标签脑补像素尺寸、比例尺长度、通道、
浓度、时间点或单位。PDF 无文本层时用 OCR 并如实标注。工作目录 `/app/work/`，
最终产物写 `/app/output/`（含 `result.json`）。输入扫描不假设固定文件名/键名，
单文件默认上限 20MB（环境变量 `FIG_MAX_FILE_BYTES` 可覆盖）。

## 3. 输出契约

必须产出 `/app/output/result.json`。除题目 `output_contract` 全部字段（缺值回填
`null`/`[]`，不改名、不删未知键）外，本包标准字段如下：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed|insufficient_evidence|input_error",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [
    {"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true}
  ],
  "export_files": [
    {"path": "figure.png", "format": "png", "status": "ok|failed",
     "width_px": 1600, "color_space": "RGB", "tool": "rsvg-convert"}
  ],
  "assets": [],
  "panels": [{"label": "A", "source": "/input/cell1.png", "channel": "DAPI",
               "pixel_size_um": 0.2, "scale_bar_um": 20.0, "scale_bar_px": 100.0}],
  "scale_bars": [{"panel": "A", "pixel_size_um": 0.2, "scale_bar_um": 20.0,
                   "scale_bar_px": 100.0, "status": "confirmed",
                   "evidence_id": "ev_003"}],
  "provenance": [{"element": "panel:A", "evidence_id": "ev_003",
                  "source_ref": "cell1.png", "confirmed": true}],
  "evidence_map": [{"id": "ev_003", "claim_kind": "pixel_size", "claim": "...",
                    "source_ref": "meta.json", "locator": {"file": "meta.json",
                    "line": 4}, "quote": "逐字原文", "status": "confirmed",
                    "basis": "text"}],
  "sources": [{"ref": "cell1.png", "path": "/input/cell1.png",
               "used_for": "显微图像面板"}],
  "uncertainty": [], "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "scaffold", "detail": "..."}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面语法见 `references/figure-grammar.md`，检查清单见
`references/contract-checklist.md`。数组为空时必须给出空数组并在
`uncertainty` 说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段，任何阶段不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial) |
| 1 抽取 | 3–7 min | ≤20 | 图像/元数据 → evidence_map + figure_spec + sources/uncertainty |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial` 骨架。
2. **抽取事实**：`python scripts/main.py extract ...` 扫描材料，读图像头
   （PNG pHYs / TIFF OME-XML / JPEG 尺寸）与元数据键值，写
   `/app/work/extraction_report.json`、`evidence_map.json`、`figure_spec.json`，
   并同步写回 result.json 的 panels/scale_bars/evidence_map/sources/uncertainty。
3. **渲染源文件**：`python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python scripts/main.py merge --result ... --evidence ... --spec ...`，
   逐条过第 6 节清单，修复方向/数值/图例不一致，补 limits，置 status。

## 5. 证据溯源与比例尺规范（本包侧重点）

- `evidence_map` 每条必须含 `locator`（file/line、file/field 或 JSON 路径）与
  `quote`（逐字原文；二进制元数据为字段原文值）；缺任一者 validate 直接报错。
- 比例尺换算只有一条：`scale_bar_px = scale_bar_um / pixel_size_um_per_px`。
  像素尺寸只来自材料数值、TIFF OME-XML `PhysicalSizeX`、TIFF `ResolutionUnit`
  或 PNG `pHYs`；显式比例尺缺失时按图像宽度约 20% 就近选取并标注“自动选取”。
- `status` 五态：`confirmed`（quote 支持 claim）、`computed`（由确认数值推导）、
  `pending_human`（需人工）、`conflict`（两来源不一致，都记录）、
  `not_reported`（材料未记载，用于显式负向核验“无像素尺寸”）。
- 渲染器把 `evidence_id`/`source_ref` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`，图元与证据可机器复核；冲突不隐藏；不虚构引用、DOI、数值；
  缺失写 `pending_human` 或 `not_reported`，无像素尺寸就不画比例尺。

## 6. 自检清单（逐条勾选，对应评分维度）

**科学正确性（实际效果）**

- [ ] 走通「材料 → 组图 → 导出」，不是套模板插画
- [ ] 每个比例尺 `px = µm/(µm/px)` 成立，单位正确，方向/标签/通道与来源一致
- [ ] 图中不出现材料中不存在的 µm、nm、像素尺寸、放大倍率
- [ ] 覆盖面板、标签、比例尺、通道标注、单位等必要图面元素
- [ ] provenance/evidence_map 每条都能定位到来源，可独立复核

**可复现与可编辑（使用增益）**

- [ ] 改 `figure_spec.json` 重跑 render 可重绘，比例尺随之更新
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**证据溯源与自动化（创新增益）**

- [ ] 文本描述 → 事实清单的抽取方法可说明（键值对 + JSON 结构双通道）
- [ ] 比例尺由 material 数值驱动，非写死模板
- [ ] 导出前合规检查（validate）真实运行

**鲁棒性与诚实降级（可靠体验）**

- [ ] 空输入、坏 JSON、缺参数、超大文件均不崩溃且有记录
- [ ] 重复运行稳定产出，异常可识别可处置
- [ ] 缺像素尺寸/缺导出工具时如实标注，不编造、不伪造 PNG/PDF

**可维护与生态（生态贡献）**

- [ ] 说明、依赖（仅标准库）、路径、边界与维护信息齐全
- [ ] 图面语法/比例尺规则/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺像素尺寸来源 → 不画比例尺，`scale_bars[].status="not_reported"`，写 uncertainty。
- 缺导出工具 → 保留 SVG，`export_files` 记 `failed`+reason，status=partial，不伪造 PNG/PDF。
- 坏 JSON/坏编码 → 捕获记录到 errors/degradations，继续处理其余材料。
- 超大文件 → 跳过并记录；大图嵌入超限转外部引用并列入 assets。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标“推测”，绝不编造数值。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成。

## 8. 脚本与依赖

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染/转换经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`
- `python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python scripts/main.py merge --result /app/output/result.json --evidence /app/work/evidence_map.json --spec /app/work/figure_spec.json --out /app/output --work /app/work`
- `python -B scripts/selftest.py`

外部工具按优先级探测：`rsvg-convert` → `inkscape` → `magick`/`convert`；全部缺失时
自动降级，不影响骨架、抽取与 SVG 生成。
