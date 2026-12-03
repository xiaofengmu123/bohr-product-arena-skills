---
name: sci-figure-text-bilingual
description: 科研图表文字修正与中英双语排版：抽取图表文字、纠错术语、生成中英双语可编辑 SVG 并导出 PNG/PDF，全程证据溯源（locator + 逐字 quote）与确定性自检（同输入两次产物一致）。适用于机制图、数据图、流程图、结构图的文字校正与双语化；不用于统计数值计算、海报美化或论文正文写作。
version: 2.1.0
---

# 科研图表文字修正与中英双语排版（sci-figure-text-bilingual）

## 1. 角色与适用场景

负责「来源图表 → 文字抽取 → 纠错/翻译 → 双语可编辑图稿 → 合规导出件」全链路。
核心动作是**只改文字**：修正错字/术语、给出目标语言的地道翻译、需要时做成中英
上下双语；图形元素（形状、箭头、曲线、数据点、误差棒、颜色、坐标、布局）一律
保持不变。适用：机制图、流程图、结构关系图、数据图的文字校正与中英双语排版。

不适用：统计数值计算与方法选择、海报封面版式、艺术插画、论文正文与文献综述。
判定成功不看美观，只看三点可检验标准：① 图中每个改动（纠正/翻译/保持不变）都能
用 locator + 逐字 quote 指回材料；② 术语规范、该保留的符号逐字保留、只改文字不改
布局；③ 交付物同时含可编辑 SVG 源文件与合规导出件（缺渲染器时如实标注 failed）。

## 2. 输入契约

运行时原始输入固定为：

- `/input/case.json`：案例标识、任务说明、材料文件路径、输出约束（output_contract）。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（SVG/PDF/PNG/JSON 等）由 case.json 指定路径，通常在 `/input/` 下。
**必须先读实际文件内容，禁止仅凭文件名或领域标签脑补基因名、术语、浓度、时间点
或单位。** SVG 用脚本抽取 `<text>`；PDF 用 pdftotext；无文本层的 PNG/PDF 用 OCR
或人工读图，并如实标注识别来源。工作目录 `/app/work/`，最终产物写 `/app/output/`。

## 3. 输出契约

必须产出 `/app/output/result.json`：**原样回填** case.json `output_contract` 的
全部字段（缺值给 `null`/`[]`，不改名、不删未知键），并增补本包字段：

```json
{
  "case_id": "<缺失填 unknown>",
  "status": "complete|partial|failed",
  "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
  "editable_source_files": [{"path": "figure.svg", "format": "svg", "layers": true, "editable_text": true}],
  "export_files": [{"path": "figure.png", "format": "png", "width_px": 1600, "height_px": 1000, "dpi": 300, "color_space": "RGB", "font_check": "rasterized", "tool": "rsvg-convert", "status": "complete", "reason": null}],
  "provenance": [{"element": "t1", "kind": "annotation", "evidence_id": "ev_001", "source_ref": "figure.svg", "mapping": "original=... -> translated=...", "version": "v1", "confirmed": true}],
  "evidence_map": [{"id": "ev_001", "claim_kind": "correction|translation|keep_as_is", "claim": "...", "source_ref": "figure.svg", "locator": {"svg_id": "label1"}, "quote": "逐字原文", "status": "confirmed|inferred|pending_human|conflict|not_reported", "basis": "svg_text|ocr", "maps_to": ["t1"], "notes": ""}],
  "sources": [{"ref": "figure.svg", "path": "/input/figure.svg", "locator": "figure", "used_for": "文字修正与双语排版"}],
  "uncertainty": [{"item": "", "reason": "", "impact": "", "mitigation": ""}],
  "pending_human": [], "errors": [], "degradations": [],
  "change_log": [{"time": "ISO8601", "action": "", "detail": ""}],
  "runtime": {"started_at": "ISO8601", "finished_at": "ISO8601", "case_keys": [], "determinism_key": "sha256"}
}
```

字段语义见 `references/contract-checklist.md`，双语规则与 text_plan schema 见
`references/bilingual-rules.md`。空数组必须说明原因，不得静默省略。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**，分四阶段；任何阶段都不等收尾才写文件。
**前 3 分钟内必须先落盘一版 `result.json`（status=partial），之后只做增量改进。**

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 实际材料 → extraction_report + evidence_map + text_plan 增量 |
| 2 成图导出 | 7–12 min | ≤20 | text_plan → figure.svg → PNG/PDF → validate |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → 终版 result.json(status) |

具体步骤（脚本均从 Skill 根目录用相对路径调用）：

1. **落骨架**：`python -B scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读不到输入也要先写 `status=partial/failed` 骨架。
2. **抽取文字**：`python -B scripts/main.py extract ...` 发现材料、抽取 SVG/PDF 文字，
   写 `/app/work/extraction_report.json`。随后**实际读文字**，形成可核对清单：每个
   label 的原文、是否错字、术语翻译、是否 keep_as_is。逐条写
   `/app/work/evidence_map.json`（locator + 逐字 quote）与 `/app/work/text_plan.json`
   （即 figure_spec，见 bilingual-rules.md），并把来源写回 result.json。
3. **生成源文件**：`python -B scripts/main.py render --spec /app/work/text_plan.json --svg /app/output/figure.svg`。
4. **导出与自检**：`python -B scripts/main.py export --svg ...`；再
   `python -B scripts/main.py validate --result /app/output/result.json --output-dir /app/output`。
5. **合并收尾**：`python -B scripts/main.py merge --result ... --evidence /app/work/evidence_map.json --spec /app/work/text_plan.json --work /app/work`，
   逐条过 §5 清单，修复错字/术语/图例不一致，补 limits，置 status。

## 5. 自检清单（逐条勾选，对应评分维度）

**实际效果（40）**
- [ ] 走通「材料→文字抽取→纠错/翻译→双语 SVG→PNG/PDF」，非套模板
- [ ] 每个改动的 original/corrected/translated 与来源逐字一致（抑制≠激活等方向性不得篡改）
- [ ] 未出现材料中不存在的基因名/术语/浓度/时间点/单位
- [ ] keep_as_is 项（基因符号、单位、p 值、面板字母）逐字未变
- [ ] 双语排版上下一体、主行在上译文在下、只改文字不改布局
- [ ] provenance/evidence_map 每条可定位到来源（locator + quote）

**使用增益（25）**
- [ ] 改 text_plan.json 重跑 render 可重绘，无需整张重画
- [ ] 输出可编辑 SVG，双击即可改文字
- [ ] change_log 如实记录动作与返工轮次

**创新增益（15）**
- [ ] 文字抽取→纠错/翻译清单的方法可说明（§6 与 bilingual-rules.md）
- [ ] 双语排版由 text_plan 驱动（items 与 evidence 同源，改数据可重绘）
- [ ] 导出前 validate 真实运行（未通过则修复，不跳过）

**可靠体验（10）**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定、determinism_key 一致、异常可识别可处置
- [ ] 缺数据/缺字体/缺渲染器时如实标注，不编造产物

**生态贡献（10）**
- [ ] 说明、依赖（仅标准库 + 可选外部渲染器）、路径、边界齐全
- [ ] 双语规则、术语保留清单、契约模板可复用
- [ ] 沉淀可分享案例与经验（不预写正式答案）

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 证据溯源与确定性（本包侧重点）

- `evidence_map` 每条必须含 `locator`（svg_id/page/anchor）与 `quote`（逐字原文）；
  缺任一者，validate 报错。`status` 五态：confirmed / inferred / pending_human /
  conflict / not_reported，语义见 contract-checklist.md。
- 渲染器把 `evidence_id`/`source_ref`/`original` 写成 SVG 的 `data-evidence-id`/
  `data-source-ref`/`data-original`，图元与证据可机器复核；`basis="ocr"` 时 sources
  标「OCR 识别，需人工复核」。
- **确定性**：同一输入、同一环境两次运行产物一致。JSON 用 sort_keys 写出、列表按
  稳定序排序、SVG 数值固定小数、无随机种子；`runtime.determinism_key` 覆盖
  evidence/provenance/sources/uncertainty/change_log(action+detail)/产物字节，不含
  时间戳。仅 started_at/finished_at 与 change_log.time 允许随运行变化。
- 冲突信息不隐藏；不虚构引用、DOI、数值；缺失写 pending_human 或 not_reported。

## 7. 降级与诚实标注

- 缺 SVG 文本层 → 用 OCR/pdftoppm，sources 标「OCR 识别，需人工复核」。
- 缺字体 → 找替代字体并记录替换；无法嵌入则 font_check 记 "none" 并写 uncertainty。
- 缺 SVG 渲染器（rsvg-convert/inkscape/magick/cairosvg 均无）→ 保留 SVG 源文件，
  export_files 记 `status=failed` + reason，result status=partial，不伪造 PNG/PDF。
- 材料缺失或矛盾 → 写 uncertainty；不确定的文字标「推测」或 pending_human，
  绝不编造基因名/术语/数值/单位。
- 所有 limitations 写入 uncertainty 与 change_log，不冒充完成；不伪造评测分数与运行结果。

## 8. 脚本与依赖

从 Skill 根目录调用，只用 Python 标准库（外部渲染器经 subprocess 调用）：

- `python -B scripts/main.py scaffold|extract|render|export|validate|merge [--input --out --work ...]`
- `python -B scripts/selftest.py`：合成演示案例端到端跑两遍，验证契约、可打开性、确定性。
- 子命令参数见 `python -B scripts/main.py --help`；实现细节见 `scripts/core_impl.py`。
