---
name: fluo-micrograph-scalebar
description: 从荧光显微图像与标定元数据抽取通道/视野/μm-per-pixel 标定，生成并编辑分层 SVG 组图（面板布局、通道 merge、比例尺、面板编号与图例），导出 PNG/PDF，并做比例尺诚信量算与期刊参数自检。核心是比例尺可溯源：每条标定带 locator 与逐字 quote，SVG 图元带 data-um-per-px/data-scale-px 供机器复核。适用于荧光显微多通道组图与比例尺标注；不用于统计数值计算、海报美化或论文正文写作。
version: 2.1.0
---

# 荧光显微组图与比例尺（fluo-micrograph-scalebar）

## 1. 角色与何时使用

负责「显微图像 + 标定元数据 → 可编辑组图 → 合规导出件」的完整链路：读取多通道
荧光图像与标定来源，按每面板的 `μm/px` 计算比例尺，布局面板（含通道 merge 合成）、
面板编号与图例，交付分层可编辑源文件与可打开的导出件。

适用：荧光/明场显微多通道组图、分面板拼版、比例尺标注与标定溯源、通道伪彩叠加。
不适用：统计数值计算与方法选择、海报封面、艺术插画美化、论文正文与文献综述。

判定成功不看美观，只看三点可检验标准：① 图中每个面板、通道、比例尺数值与单位都能
追溯到材料；② 比例尺 `scale_px × μm/px` 与标注数值逐项一致，改标定后可重绘；
③ 交付物同时含可编辑 SVG 源文件与真实导出件（无导出器时如实标注失败）。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、输出约束（含 `output_contract`）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（显微图像 PNG/TIFF/JPEG/BMP/GIF，以及标定元数据 JSON/YAML/CSV）由
case.json 指定路径，通常在 `/input/` 下。**必须先读实际文件内容，禁止仅凭文件名或
领域标签脑补通道名、颜色、μm/px、倍数、时间点或单位。** 图像尺寸由脚本解析真实
字节得到；无文本层或无法解析时如实标注。工作目录 `/app/work/`，最终产物写
`/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：原样回填 `case.json` 中 `output_contract` 声明的
全部字段（缺值给 `null`/`[]`，不改名、不删未知键），并增补本包健壮性字段
`case_id`、`status`、`primary_outputs`、`editable_source_files`、`export_files`、
`provenance`、`evidence_map`、`sources`、`uncertainty`、`pending_human`、`errors`、
`degradations`、`change_log`、`runtime`。字段语义见
`references/contract-checklist.md`；比例尺规则见 `references/scalebar-rules.md`。
各数组为空时必须在对应字段或 `uncertainty` 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 标定 | 3–7 min | ≤20 | 实际材料 → calibration.json + evidence_map.json + 增量 |
| 2 成图导出 | 7–12 min | ≤20 | calibration.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读取失败也要先写 `status=partial/failed` 骨架。
2. **抽取标定**：`python scripts/main.py calibrate ...` 发现材料，解析每张图像的
   `μm/px`（来源优先级见 `references/scalebar-rules.md` §1），写
   `/app/work/calibration.json` 与 `/app/work/evidence_map.json`（每条带 locator +
   逐字 quote），并把来源写回 result.json 的 sources/uncertainty。
3. **生成源文件**：`python scripts/main.py render ...` 由标定表派生组图布局与比例尺，
   渲染 `/app/output/figure.svg`，并把嵌图素材写到 `/app/output/assets/`。
4. **导出**：`python scripts/main.py export --svg /app/output/figure.svg ...`，
   SVG → PNG/PDF（外部渲染器逐级降级），写 `/app/work/export_records.json`。
5. **合并收尾与复核**：`python scripts/main.py merge --result ... ` 合并
   calibration/evidence/provenance 并回填产物清单、置 status；随后
   `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output`
   逐条过自检清单，修复实体/方向/图例不一致，补 limitations。

## 5. 证据溯源规范（本包侧重点：比例尺可溯源）

- 每个关键标定/通道/比例尺数值都必须指回材料逐字片段：`evidence_map` 每条含
  `locator`（结构化定位）与 `quote`（逐字原文），缺任一者 validate 报错。
- `status` 五态：`confirmed`（quote 支持）、`inferred`（合理推断，notes 写推理）、
  `pending_human`（需人工）、`conflict`（两来源不一致都记录）、`not_reported`
  （材料未记载，用于显式负向核验「无 μm/px」）。
- 渲染器把 `μm/px`、`scale_px`、`calibration_source` 写成 SVG 的
  `data-um-per-px`/`data-scale-px`/`data-source-ref` 属性，比例尺长度可机器复核；
  冲突信息不隐藏，缺失写 pending_human 或 not_reported，不虚构引用与数值。

## 6. 自检清单（逐条勾选，对应评分维度）

见 `references/contract-checklist.md` §4 的完整清单；交付前运行
`python -B scripts/selftest.py`（退出码 0 为通过）。核心条目：

- [ ] 每个面板 `μm/px`、通道、颜色与来源一致，不出现材料外数值/单位
- [ ] 比例尺诚信：`scale_px × μm/px == label`，validate 真实量算通过
- [ ] 改标定值重跑 render 能重绘；SVG 可编辑、标签不改整张重画
- [ ] 缺数据/缺字体/缺导出器如实标注，不编造评测分数与运行结果

## 7. 降级与诚实标注

- 缺 `μm/px` → 该面板不画比例尺，`calibration_status=missing`，写 uncertainty。
- 缺 PNG 解码（隔行/罕见位深）→ 不合成 merge，保留原图并标注降级。
- 缺 SVG 渲染器（rsvg-convert/ImageMagick/Inkscape 均无）→ 保留 SVG，
  `export_files` 记 `failed`+`reason`，`status=partial`，不伪造 PNG/PDF。
- 缺字体 → 用 Arial/Helvetica 通用无衬线族，导出缺字时 `font_check` 标注。
- 材料缺失或矛盾 → 写 uncertainty；不确定的实体不画或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不得在 result.json 冒充完成。

## 8. 脚本

从 Skill 根目录调用，全部只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py calibrate --input /input --out /app/output --work /app/work`
- `python scripts/main.py render --input /input --out /app/output --work /app/work`
- `python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`
- `python scripts/main.py validate --result /app/output/result.json --output-dir /app/output --work /app/work`
- `python scripts/main.py merge --result /app/output/result.json --work /app/work`
- `python -B scripts/selftest.py`

## 9. 边界

- 一个 Skill 只解决一类任务：荧光/明场显微组图与比例尺；不做通用机制图、统计计算
  或海报美化。
- 没有真实材料时输出「材料不足」而不是示例填充；不预写正式答案。
- 交付前在非作者环境（不同机器/Python 版本）重跑 selftest 验证可移植性。
