---
name: sci-bilingual-text-editor
description: 从科研图材料抽取图内文字，修正错别字/单位/上下标/基因符号/标点并做中英双语排版，产出可溯源、可编辑的分层 SVG 与真实 PNG/PDF，并按 case.json 的 output_contract 完整回填 result.json（含 change_log）。核心强化点是规范元素寻址（data-eid）与单一事实源（text_model）：图面与 content_map/evidence_map 同源生成，渲染前 lint、渲染后 verify 双段校验。适用于文字勘误、双语标签重排、图例/轴标签/单位符号修正；不用于统计数值计算、海报美化或论文正文。
version: 3.0.0
---

# 科研绘图·文字修正与中英双语排版（sci-bilingual-text-editor）

## 1. 角色与何时使用

负责「科研图材料 → 文字清单 → 修正/双语方案 → 可编辑图稿 → 合规导出」全链路。
判定成功看四点可检验标准：① 每条修正/译文都能指回来源元素 `data-eid` 与逐字
`quote`；② 基因名/蛋白质符号/缩写未被翻译改写；③ 只改文字，科学内容与版面几何
不被篡改；④ 交付物同时含可编辑 SVG 与真实导出件，result.json 逐字段对齐契约。

适用：科研示意图文字纠错、中英双语标签重排、图例/轴标签/单位符号修正、上下标与
基因斜体修正。不适用：统计数值计算、海报封面版式、艺术插画、论文正文写作。

## 2. 输入契约

运行时固定输入：

- `/input/case.json`：`case_id`、任务说明、`output_contract`、材料路径、修正要求。
- `/input/task.md`：题目总体要求与评分维度。

材料文件（SVG/PDF/位图/文本）由 case.json 指定，通常在 `/input/` 下。**必须先读
实际文件内容，禁止仅凭文件名或领域标签脑补文字、单位、命名。** 工作目录
`/app/work/`，最终产物写 `/app/output/`（含 result.json）。输入用 utf-8-sig 容错，
单文件超 2MB 跳过并记录。

## 3. 输出契约

必须产出 `/app/output/result.json`。内容两部分：

1. **契约键原样回填**：读 case.json 的 `output_contract`（兼容 `outputContract`/
   `contract`/`result_schema` 等键），全部字段缺值给 `null`/`[]`/`{}`，不改名、不删键。
2. **标准键增补**：`case_id`、`status`、`editable_source`、`export_artifact`、
   `content_map`、`compliance_checks`、`exceptions`、`primary_outputs`、
   `editable_source_files`、`export_files`、`provenance`、`evidence_map`、`sources`、
   `uncertainty`、`pending_human`、`errors`、`degradations`、`change_log`、`runtime`。

`status` 用 `complete|partial|failed`；`evidence_map` 每条必含 `locator`+`quote`
（逐字）；`content_map` 为 text/correction/translation 三类条目。字段语义与机检口径
见 `references/contract-checklist.md`，修正与双语排版规范见
`references/bilingual-rules.md`。

## 4. 执行流程与时间预算

总预算 **900 秒、64 次模型请求**。单向幂等流水线，任何阶段都先落盘再增量改进。
**前 3 分钟内必须先写一版 result.json（status=partial），之后只做增量改进，不整段
重写。** 外部渲染器（rsvg-convert/inkscape/cairosvg）经 subprocess 调用，缺省时
诚实降级。

| 阶段 | 时间 | 请求预算 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架 | 0–3 min | ≤8 | case.json + task.md → result.json(partial) + /app/work |
| 1 抽取 | 3–7 min | ≤20 | 材料 → instrumented SVG + text_inventory + text_model 模板 |
| 2 校验成图 | 7–12 min | ≤20 | text_model → lint → figure.svg → PNG/PDF → verify |
| 3 复核收尾 | 12–15 min | ≤16 | 产物 + 清单 → 修复 → finalize 终版 result.json |

具体步骤（脚本均在 Skill 根目录用相对路径调用）：

1. **落骨架**：`python scripts/main.py scaffold --input /input --out /app/output --work /app/work`。
   读不到 case.json 也要先写 status=partial/failed 骨架，缺契约用默认字段并写 uncertainty。
2. **抽取文字**：`python scripts/main.py extract ...`。脚本给每个 `<text>` 注入
   `data-eid`，写 `/app/work/text_inventory.json` 与 `text_model.json` 模板（另写
   `instrumented_source.svg` 供核对 eid）。随后**逐条读实际原文**，形成修正/译文
   方案：`corrected_text`、`issue_kind`、`segments`、`translation`、`bilingual_mode`、
   `evidence`（locator=`source.svg#eid`，quote=原文逐字）。位图/无文本层输入先
   视觉识读/OCR 补文字与坐标，`evidence.basis="ocr"`。
3. **渲染前校验**：`python scripts/main.py lint --model /app/work/text_model.json --inventory /app/work/text_inventory.json`。
   校验 eid 引用可解析、quote 与源逐字命中、保护符号未被译改；有 error 就回改 model。
4. **生成源文件**：`python scripts/main.py build --model ... --svg <源.svg> --out /app/output/figure.svg`
   （位图输入改用 `--raster <位图>`）。脚本只做 model→SVG 的确定性映射，改文字不动几何。
5. **导出与自检**：`python scripts/main.py export --svg /app/output/figure.svg --out /app/output --work /app/work`；
   再 `python scripts/main.py verify --result /app/output/result.json --output-dir /app/output`。
6. **合并收尾**：`python scripts/main.py finalize --result /app/output/result.json --model /app/work/text_model.json --work /app/work`。
   从 text_model 同源派生 content_map/evidence_map/provenance/compliance_checks，
   回填 editable_source/export_artifact/exceptions，置终态 status，逐条过 §5 清单。

## 5. 自检清单（提交前逐条勾选）

**实际效果**
- [ ] 走通「材料→文字清单→修正/双语→SVG→导出」，不是套模板插画
- [ ] 每条修正/翻译都带 locator + 逐字 quote，可独立复核
- [ ] 图中不出现材料不存在的基因名/浓度/时间点/单位；上下标、单位、斜体逐项正确
- [ ] 保护符号（基因名/蛋白缩写/单位）未被翻译改写
- [ ] 双语主行清晰、副行字号 0.75–0.8 倍、基线对齐、不遮挡数据
- [ ] content_map/evidence_map 与 SVG 的 data-eid 一一对应

**使用增益**
- [ ] 改 text_model.json 重跑 build 能重绘（确定性映射）
- [ ] 输出可编辑 SVG（文字是真实 `<text>`），改标签不整张重画
- [ ] change_log 如实记录人工修改量与返工轮次

**创新增益**
- [ ] 图内文字抽取方法可说明（SVG/位图/PDF 三路径，见 bilingual-rules.md）
- [ ] text_model 单一事实源同源生成图面与 content_map/evidence_map
- [ ] lint（渲染前）/verify（渲染后）双段校验真实运行

**可靠体验**
- [ ] 按本文件步骤可独立完成一次出图
- [ ] 重复运行稳定产出（data-eid 文档序寻址、确定性渲染）
- [ ] 缺数据/缺字体/缺渲染器时如实降级并写 uncertainty/change_log，不编造

**生态贡献**
- [ ] 说明、依赖、路径、边界与维护信息齐全（依赖仅标准库）
- [ ] 修正分类词表/保护符号规则/双语排版规范/导出预设可复用
- [ ] 不预写正式答案、不伪造评测分数与运行结果

交付前运行 `python -B scripts/selftest.py`（退出码 0 为通过）。

## 6. 降级与诚实标注

- 缺 PDF/位图文本层 → OCR/视觉识读，sources 标「OCR 识别，需人工复核」。
- 缺字体 → 用 font-family 回退链并记录替换；无法嵌入则写 uncertainty。
- 缺渲染器 → 保留可编辑 SVG，export_files/export_artifact 记 `failed`+`reason`，
  写入 exceptions，status=partial，**不伪造 PNG/PDF**。
- 材料缺失/矛盾 → 写 uncertainty；不确定的文字不写或标「推测」，绝不编造。
- 所有 limitations 写入 uncertainty 与 change_log，不在 result.json 冒充完成；
  不伪造评测分数与运行结果。

## 7. 脚本

从 Skill 根目录用相对路径调用，只用 Python 标准库：

- `python scripts/main.py scaffold --input /input --out /app/output --work /app/work`
- `python scripts/main.py extract --input /input --out /app/output --work /app/work`
- `python scripts/main.py lint --model <model.json> --inventory <inventory.json>`
- `python scripts/main.py build --model <model.json> --svg <in.svg> --out <out.svg>`
- `python scripts/main.py build --model <model.json> --raster <位图> --out <out.svg>`
- `python scripts/main.py export --svg <in.svg> --out <dir> --work <dir>`
- `python scripts/main.py verify --result <result.json> --output-dir <dir>`
- `python scripts/main.py finalize --result <result.json> --model <model.json> --work <dir>`
- `python -B scripts/selftest.py`（交付前自检，退出码 0 为通过）

实现见 `scripts/main.py`（薄调度）与 `scripts/core_impl.py`（实现）。

## 8. 架构差异点（本包设计取舍）

相对通用「plan → render → validate」图稿包，本包做出四项明显不同的取舍：

1. **规范元素寻址（data-eid）**：extract 按文档序给每个 `<text>` 注入稳定
   `data-eid`，edit manifest 只按 eid 定位，杜绝 id 缺失/重复文本歧义。
2. **单一事实源 text_model.json**：inventory/edits/evidence/layout 集中一个中间
   表示，SVG 图面与 result.json 的 content_map/evidence_map 同源派生，无漂移。
3. **双段校验顺序**：渲染前 `lint`（引用可解析、quote 逐字命中、保护符号不译、
   无虚构内容）→ 渲染后 `verify`（产物签名与契约完整性）。
4. **单向幂等流水线**：instrument→lint→build→export→verify→finalize，每步只读自己
   的输入、只写自己的输出、追加 change_log，重跑字节级一致。

## 9. 边界

- 一个 Skill 只解决「文字修正 + 双语排版」一类任务，不做通用大而全的画图器。
- 没有真实材料时输出「材料不足」与缺口清单，不用示例填充。
- 示例内容一律标注「示例，非正式案例结果」，不预写正式答案与测试产物。
