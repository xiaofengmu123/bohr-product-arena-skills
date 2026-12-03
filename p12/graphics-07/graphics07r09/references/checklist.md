# 荧光显微组图·契约与自检清单

本文件是 SKILL.md 的补充：给出 result.json 字段语义、比例尺换算公式、
以及交付前逐条勾选清单（对应评分维度）。SKILL.md 是唯一入口，本文件仅作
细则参考，不替代 SKILL.md。

## 1. result.json 字段语义

| 字段 | 含义 | 缺失时 |
|---|---|---|
| `case_id` | 案例标识，取 case.json 的 case_id/id/challenge_id，否则 `unknown` | 填 unknown |
| `status` | `complete` / `partial` / `failed`，必须诚实 | partial |
| `output_contract` | case.json 里 output_contract **原样回填**，缺值给 null/[]，不改名不删未知键 | {} |
| `primary_outputs` | 主产物路径 + kind | [] |
| `editable_source_files` | 可编辑源文件（分层 SVG），`layers/editable_text` 布尔 | [] |
| `export_files` | 导出件逐条记录：format/tool/width/height/dpi/color_space/font_check | [] |
| `scale_bars` | 每面板比例尺：length_um / length_px / pixel_size_um / locator | [] |
| `panels` | 每面板 label/channel/color + scale_bar 摘要 | [] |
| `provenance` | 图元 → 证据映射，`element` 对 `evidence_id` 互指 | [] |
| `evidence_map` | 关键结论条目，每条**必含 locator + 逐字 quote** | 报错 |
| `sources` | 材料文件：ref/path/used_for | [] |
| `uncertainty` | item/reason/impact/mitigation，不静默省略 | 说明原因 |
| `pending_human` | 需人工确认项 | [] |
| `errors` / `degradations` | 运行异常与降级 | [] |
| `change_log` | 时间 + action + detail，如实记录返工 | 至少一条 |
| `runtime` | started_at + case_keys | {} |

## 2. 比例尺换算公式（必须写进 evidence_map）

```
pixel_size_um   单位换算：nm → µm 除以 1000；pixels_per_um → 取倒数
target_um       = image_width_px × pixel_size_um × 0.25（目标占图宽约 1/4）
length_um       = nice_ceil(target_um)   # 1/2/5 × 10^n 规整
length_px       = round(length_um / pixel_size_um)
显示像素长度     = length_px × s          # s = 面板显示宽 / 原始图宽
```

- 像素尺寸优先级：case.json 显式字段 > 图像元数据（PNG pHYs / TIFF OME-XML
  PhysicalSizeX / TIFF XResolution）> 不可得时记 `pending_human`，**不得编造**。
- TIFF XResolution 单位=2（英寸）时 1 英寸=25400 µm；单位=3（cm）时 1 cm=10000 µm；
  但屏幕默认 72/96 dpi 通常无显微镜意义，须在 notes 说明。

## 3. 交付前逐条自检（对应评分维度）

**实际效果（40）**
- [ ] 走通「材料 → 图元规格 → 分层 SVG → 导出件」，不是套模板插画
- [ ] 每个面板的通道名、颜色、字母标签与材料一致（DAPI=蓝、GFP=绿等）
- [ ] 比例尺物理长度、像素长度、像素尺寸三者自洽，可回算验证
- [ ] 图中不出现材料中不存在的通道名 / 浓度 / 时间点 / 单位
- [ ] 图例项与面板通道、配色逐项一致
- [ ] 每面板含：图元、通道标注、字母编号、比例尺（或未标定说明）

**使用增益（25）**
- [ ] 改 spec 重跑 `render` 能重绘，改数据不必整张重画
- [ ] SVG 分层可编辑（layer-panels / layer-scalebars / layer-legend / layer-title）
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 比例尺换算方法在 SKILL.md/本文件可说明（nice_ceil 公式）
- [ ] 通道颜色由名称规则映射（channel_color），图例与面板同源
- [ ] `validate` 真实运行且退出码 0，不伪造

**可靠体验（10）**
- [ ] 按 SKILL.md 步骤可独立完成一次出图
- [ ] 重复运行同一输入产出稳定（确定性布局、固定默认值）
- [ ] 缺数据 / 缺渲染器 / 坏 JSON 时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界齐全（SKILL.md + 本文件）
- [ ] 默认配色、比例尺规整、SVG 分层模板可复用
- [ ] selftest.py 可沉淀为案例经验，不预写正式答案

## 4. 降级策略（不编造原则）

| 场景 | 处置 |
|---|---|
| case.json 缺失/坏 JSON | status=partial，uncertainty 说明，case_id=unknown，继续处理其他材料 |
| 缺 pixel_size_um 且图像无元数据 | 比例尺不画，写 pending_human + uncertainty，不填假数值 |
| TIFF 无法解码像素 | 保留元数据抽取与换算，SVG 面板标「图像未嵌入」，sources 记 OCR/需转换 |
| 无 rsvg-convert/inkscape/cairosvg | export_files 记 failed+reason，保留 SVG，status=partial |
| 缺中文字体 | 文字用 sans-serif，导出 font_check="rasterized"；无法嵌入记 uncertainty |

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过），再运行
`python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
