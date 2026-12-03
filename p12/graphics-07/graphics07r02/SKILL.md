---
name: fluo-composite-figure
description: 荧光显微组图与比例尺专用 Skill。以「物理单位优先 + 单一事实源」为核心：从荧光通道图像与元数据抽取通道模型（名称/伪彩色/源图/显示范围）与像素尺寸，按 bar_px = length_um / pixel_size × scale_factor 计算并绘制物理正确的比例尺，做通道伪彩色与加权合并、中心裁剪与统一缩放，组装成分层可编辑 SVG（面板字母/通道名/图例/比例尺，图元带 data-evidence-*），导出 PNG/PDF，并按 case.json 的 output_contract 完整回填 result.json（含 evidence_map 的 locator + 逐字 quote）。适用于荧光显微单通道/合并图组图、比例尺校准与期刊化导出；不用于图像去噪/分割等分析、统计数值计算或海报美化。
version: 1.0.0
---

# 荧光显微组图与比例尺（fluo-composite-figure）

## 1. 角色与何时使用

负责「荧光通道图像 + 像素尺寸/通道元数据 → 组图 spec → 通道合并 → 带比例尺的可编辑图稿 →
合规导出件 → result.json」的完整链路。判定成功不看美观，只看三点可检验标准：
① 每个通道名/伪彩色/像素尺寸/比例尺长度都能追溯到材料（locator + 逐字 quote），图中不出现
材料不存在的通道或 µm 值；② 比例尺按物理量纲计算，图像缩放后仍与真实尺寸一致；
③ 交付物同时含可编辑 SVG、面板 PNG、导出件与满足 output_contract 的 result.json。

不适用：图像去噪/分割/共定位分析等定量图像处理、统计绘图、海报美化、论文正文写作。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、`output_contract`、像素尺寸与通道信息。
- `/input/task.md`：题目总体要求与评分维度。
- 材料（荧光通道 PNG/TIFF、元数据 JSON）由 case.json 指定路径或放在 `/input/` 下，脚本自动发现
  （`*.png/*.tif/*.tiff/*.jpg/*.jpeg/*.bmp`）。

**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补通道名、伪彩色、像素尺寸、比例尺长度。**
工作目录 `/app/work/`，最终产物写 `/app/output/`（含 `result.json`）。脚本只用 Python 标准库。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 case.json 中 `output_contract` 声明的全部字段**
（dict 的 `required/fields/properties` 或字段名列表，缺值给 `null`/`[]`，不改名不删未知键），并保证
以下键存在：`case_id`、`status`、`primary_outputs`、`editable_source_files`、`export_files`、
`provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、
`degradations`、`change_log`、`runtime`。`status` 取
`complete | partial | failed | insufficient_evidence | input_error`。

组图语法见 `references/figure-grammar.md`，契约自检见 `references/contract-checklist.md`。
数组为空时必须在 `uncertainty`/`errors` 说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) |
| 1 抽取建模 | 3–7 min | ≤20 | 图像/元数据 → image_manifest + figure_spec + evidence |
| 2 合并成图 | 7–12 min | ≤20 | spec → compose → check → figure.svg → PNG/PDF |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也先写 `status=partial/failed/insufficient_evidence` 骨架。
2. **读取材料**：`python scripts/main.py inspect ...` 发现图像并读 PNG/TIFF 头（宽/高/位深/
   OME-XML 像素尺寸），写 `/app/work/image_manifest.json` 与 `/app/work/inspect_evidence.json`。
   随后用 read_image 逐张确认内容，用 read 读 case.json 逐字片段，形成可核对清单：通道名、
   伪彩色、源图、显示范围、像素尺寸（µm/px）、比例尺长度、面板布局。
3. **撰写 spec**：Agent 写 `/app/work/figure_spec.json`（通道 + 面板 + 画布 + 比例尺），
   每条科学事实带 `evidence_id` 与 `source_ref`。
4. **渲染前 check**：`python scripts/main.py check --spec ... --manifest ...` 校验像素尺寸/颜色/
   比例尺物理量纲/图例同源，失败即报错（快速失败，不产出错误图面）。
5. **合并与成图**：`python scripts/main.py compose ...` 做通道伪彩色、加权合并、中心裁剪与统一
   缩放 → `panels/*.png` + `panels_map.json` + `scale_map.json`；再
   `python scripts/main.py render ...` 组装分层可编辑 `figure.svg`（面板字母/通道名/图例/比例尺）。
6. **导出与自检**：`python scripts/main.py export --svg ...`（外部渲染器优先，缺失记 failed）；
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
7. **合并收尾**：`python scripts/main.py finalize ...` 合并 evidence/provenance/sources，
   逐条过 §6 清单，修复通道/比例尺/图例不一致，补 limitations，置 status。

快捷方式：`python scripts/main.py run --input /input --out /app/output --work /app/work`
先执行 scaffold→inspect；若 `/app/work/figure_spec.json` 已存在，续跑 compose→check→render→export。
任一步异常都保留已写产物并记录到 errors/degradations。

## 5. 比例尺物理量纲与通道模型（本版侧重点）

- **物理单位优先**：`bar_px = length_um / pixel_size_um_per_px × scale_factor`，
  `scale_factor = panel_w_px / crop_w`（中心裁剪后边长）。`check` 为每个面板计算并落盘
  `scale_map.json`，渲染与 `validate` 都用同一数值，杜绝「图像缩放后按原像素画比例尺」的量级错误。
- **像素尺寸必须溯源**：来自 case.json、TIFF/OME-XML 的 `PhysicalSizeX` 或题面文字；缺失时
  `check` 报错并写 `pending_human`，**绝不编造 µm**。
- **通道模型单一事实源**：`channels` 同时声明名称/伪彩色/源图/显示范围；单通道面板用
  `channel.color` 伪彩色，merge 面板 = `min(255, Σ n_c·color_c)`，图例色块与 merge 通道集合
  由同一 `channels` 派生，不二次维护。改颜色或改比例尺只改 spec，重跑 compose/render 即可。
- **证据溯源**：`evidence_map` 每条必须含 `locator`（结构化定位）与 `quote`（逐字原文），缺任一者
  validate 报错；`status` 五态 `confirmed/inferred/pending_human/conflict/not_reported`；
  图像头测量证据 `basis=binary_header`。渲染器把 `data-evidence-id`/`data-source-ref` 写入 SVG。

## 6. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料 → spec → check → compose → SVG → 导出」，不是套模板插画
- [ ] 每个通道名/伪彩色/源图与材料一致；merge 面板颜色 = 各通道色加权和
- [ ] 比例尺 `bar_px = length_um / pixel_size × scale_factor`，缩放后仍物理正确
- [ ] 图中不出现材料中不存在的通道名/颜色/µm 值/单位
- [ ] 覆盖面板、面板字母、通道名、图例、比例尺、合并图等必要图面元素
- [ ] evidence_map 每条含 locator + 逐字 quote，可独立复核

**使用增益（25）**
- [ ] 改 spec 重跑 compose/render 即可确定性重绘；改通道颜色不重写像素合并逻辑
- [ ] 输出可编辑 SVG，改标签/比例尺/布局不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益（15）**
- [ ] 「物理单位优先」的比例尺抽取方法可说明（§5 + references/figure-grammar.md）
- [ ] 通道伪彩色/合并/图例三者同源（channel.color 单一事实源）
- [ ] 渲染前 `check` 与渲染后 `validate` 真实运行（两道校验，量纲 + 契约）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（纯标准库 PNG 编解码、确定性布局，无随机）
- [ ] 缺像素尺寸/缺通道/缺渲染器/导出失败时如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 通道模型/比例尺语法/PNG 标准库编解码/导出预设可复用
- [ ] 沉淀可分享的案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 7. 降级与诚实标注

- 缺像素尺寸 → 比例尺记 `pending_human`，面板只画图像与标签，绝不猜测 µm。
- TIFF 像素解码不在标准库范围 → `inspect` 只读 TIFF 头（宽/高/OME-XML）；无法解码时记录
  degradation，让 Agent 用 Pillow/ImageMagick 先转 8-bit PNG，或改用 PNG 源图。
- 坏 PNG/坏 JSON/坏编码/空输入 → 捕获并记录到 `errors`/`degradations`，继续处理其余材料；
  空输入退出码 0，status 诚实。
- 外部渲染器（rsvg-convert/inkscape/cairosvg）缺失 → `export_files` 记 `failed + reason`，
  SVG 始终是带完整文本的权威可编辑源文件，不伪造「已嵌入字体」声明。
- 单文件超 8MB → 截断读取并记录；图像超大时降采样到 `panel_w_px`，并记录缩放因子。
- 所有 limitations 写入 `uncertainty` 与 `change_log`，不在 result.json 冒充完成；不伪造评测分数。

## 8. 脚本

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py inspect --input /input --out /app/output --work /app/work`
- `python scripts/main.py compose --spec <figure_spec.json> --manifest <image_manifest.json> --out <dir> --work <dir>`
- `python scripts/main.py check --spec <figure_spec.json> --manifest <image_manifest.json>`
- `python scripts/main.py render --spec <figure_spec.json> --svg <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
- `python scripts/main.py finalize --result ... --evidence <evidence.json> --spec <figure_spec.json>`
- `python scripts/main.py run --input /input --out /app/output --work /app/work`
- `python -B scripts/selftest.py`

实现拆分为 `scripts/main.py`（薄调度层）与 `scripts/pipeline.py`（发现/图像头解析/PNG 编解码/
通道合并/比例尺量纲/spec 校验/SVG 渲染/导出/契约校验/合并）。
