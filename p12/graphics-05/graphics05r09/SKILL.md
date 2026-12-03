---
name: xrd-figure-auditor
description: 对 XRD（X 射线衍射）图稿执行可溯源的自查与修复：从论文、数据表或现有图稿抽取峰位、晶面指数、物相、坐标轴与图例，核对差异并重建分层可编辑 SVG，导出 PNG/PDF，输出满足 case.json output_contract 的 result.json。适用于 XRD 谱图纠错与重绘；不用于统计建模、非 XRD 图或正文写作。
version: 1.0.0
---

# XRD 图稿自查与修复

## 1. 角色与何时使用

本 Skill 负责「XRD 材料 → 自查清单 → 修复图稿 → 合规交付」全链路。当 `/input/case.json` 要求检查、修复或重绘 XRD 图稿时使用；非 XRD 统计图、海报美化、正文写作不用。

成功只看三条可检验标准：① 峰位、晶面指数、物相、坐标轴、图例每一项都能回溯到材料逐字片段；② 图稿与数据逐项一致，改数据后可重绘；③ 交付可编辑源文件与真实导出件，result.json 完整满足 output_contract。

## 2. 输入契约

- `/input/case.json`：案例标识、任务说明、材料路径、`output_contract`。
- `/input/task.md`：题目总体要求与评分维度。
- 材料（论文 PDF、数据表、峰位清单、现有图稿）由 case.json 指定路径，通常在 `/input/` 下。

必须先读实际文件内容，禁止仅凭文件名脑补峰位、晶面、物相或单位。工作目录 `/app/work/`，产物写 `/app/output/`（含 result.json）。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填 case.json 的 output_contract 全部字段**（缺失填 `null`/`[]`，不改名、不删未知键），并增补：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "kind": "svg", "layers": true, "editable_text": true, "note": ""}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1200, "height_px": 760, "dpi": 96, "color_space": "RGB", "font_check": "rasterized", "tool": "python-stdlib", "note": ""}],
  "provenance": [{"element": "pk1", "kind": "peak", "evidence_id": "ev_001", "source_ref": "data.csv", "mapping": "peak 2θ=26.6°, hkl=(111)", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "peak", "claim": "26.6° 处存在 (111) 衍射峰", "source_ref": "data.csv", "locator": {"line": 42, "anchor": "2θ 列"}, "quote": "26.60, 850.2", "status": "confirmed", "basis": "data", "maps_to": ["pk1"], "notes": ""}],
  "sources": [{"ref": "data.csv", "path": "/input/data.csv", "used_for": "峰位与强度"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [],
  "errors": [],
  "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "case_keys": []}
}
```

字段语义与图面语法见 `references/contract-checklist.md`。数组为空必须在对应字段或 uncertainty 中说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，四阶段；任何阶段都不等收尾才写文件。**前 3 分钟必须先落盘一版 result.json（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json+task.md → result.json(partial)+/app/work |
| 1 自查抽取 | 3–7 min | ≤20 | 实际材料 → evidence_map.json + figure_spec.json + sources/uncertainty |
| 2 成图导出 | 7–12 min | ≤20 | figure_spec.json → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物+清单 → 修复 → 终版 result.json |

步骤（脚本从 Skill 根目录相对路径调用）：

1. **落骨架**：`python3 scripts/main.py scaffold --input /input --out /app/output --work /app/work`。读取失败也先写 status=partial/failed。
2. **自查抽取**：`python3 scripts/main.py extract ...` 发现材料并抽取 PDF 文本、数据表与峰位清单，写 `/app/work/extraction_report.json`。随后读实际文本形成自查清单：峰位（2θ）、晶面指数、物相、坐标轴、图例、单位。每条写 `/app/work/evidence_map.json`（locator+逐字 quote）与 `/app/work/figure_spec.json`。
3. **生成源文件**：`python3 scripts/main.py render --spec /app/work/figure_spec.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python3 scripts/main.py export ...`；再 `python3 scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python3 scripts/main.py merge ...`，逐条过 §7 清单，修复峰位/晶面/图例不一致，补 limits，置 status。

## 5. XRD 自查规则

- 坐标轴：X 为 2θ（°），Y 为强度（a.u./counts）；量程覆盖全部峰并留边，不裁峰。
- 峰位：标注 2θ 与数据峰逐一对应，不凭空增加或张冠李戴。
- 晶面：hkl 与物相/卡片号匹配，标注在峰顶附近。
- 物相：物相名、晶体学描述与材料/卡片一致，卡片号（如 JCPDS 34-0394）如实记录。
- 图例：颜色/线型/样品名与曲线逐项一致，多谱 offset 显式标注。
- 不出现材料中不存在的峰位、晶面、物相或单位；缺失写 not_reported。

## 6. 证据溯源规范

每个关键结论/峰位/图元都能指回材料逐字片段：evidence_map 每条必含 `locator`（page/section/line/anchor）与 `quote`（逐字原文），缺一 validate 报错。status 五态：`confirmed` / `inferred` / `pending_human` / `conflict` / `not_reported`。渲染器把 evidence_id 写为 SVG 的 `data-evidence-id`，图元与证据可机器复核。冲突不隐藏；不虚构引用、卡片号、数值。

## 7. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→自查→修复→导出」，不是套模板插画
- [ ] 峰位/晶面/物相/坐标/图例与来源一致（晶面不标错、峰位不偏移、量程不裁峰）
- [ ] 图中不出现材料中不存在的峰位/晶面/物相/单位
- [ ] 图例、配色、标记与数据逐项一致
- [ ] 覆盖坐标轴、刻度、峰标、图例、单位、子图编号等必要元素
- [ ] provenance/evidence_map 每条可定位到来源、可独立复核

**使用增益（25）**
- [ ] 改数据可重绘（改 spec 重跑 render）
- [ ] 输出可编辑 SVG，改标签不整张重画
- [ ] change_log 如实记录人工修改与返工轮次

**创新增益（15）**
- [ ] 文字/数据表→峰位与物相清单的抽取方法可说明（§5–§6）
- [ ] 数据表驱动图例与峰标重绘（legend/peaks 与 patterns 同源）
- [ ] 导出前合规检查（validate）真实运行

**可靠体验（10）**
- [ ] 按本文件可独立完成一次出图
- [ ] 重复运行结果稳定（确定性布局、固定种子）
- [ ] 缺数据/缺字体/导出失败如实标注，不编造

**生态贡献（10）**
- [ ] 说明、依赖、路径、边界与维护信息齐全
- [ ] 模板/配色/图例规范/导出预设可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python3 scripts/selftest.py`（退出码 0 通过）。

## 8. 降级与诚实标注

- 缺 PDF 文本层 → pdftoppm/OCR，sources 标「OCR 识别，需人工复核」。
- 无外部渲染器 → 纯 Python 栅格化 PNG、写最小矢量 PDF，export_files 记 `tool="python-stdlib"` 与说明。
- 缺字体 → `font_check="none"` 并写 uncertainty。
- 渲染/导出失败 → 保留 SVG 源文件，export_files 记 `failed+reason`，status=partial，不伪造产物。
- 材料缺失或矛盾 → 写 uncertainty；不确定的峰/晶面不画或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；不伪造评测分数与运行结果。

## 9. 脚本

全部 Python 标准库，从 Skill 根目录相对调用：

- `python3 scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python3 scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python3 scripts/main.py render --spec <spec.json> --svg <out.svg>`
- `python3 scripts/main.py export --svg <in.svg> --out <dir> --work <dir> --spec <spec.json>`
- `python3 scripts/main.py validate --result <result.json> --output-dir <dir>`
- `python3 scripts/main.py merge --result <result.json> --evidence <evidence.json> --spec <spec.json> --work <dir>`
- `python3 scripts/selftest.py`
