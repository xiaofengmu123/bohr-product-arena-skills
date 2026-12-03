---
name: slides-01
description: 论文/汇报稿转学术 PPT（slides-01）Skill：以证据溯源与模板继承为核心，把科研材料转成可讲、可核验、可编辑的学术 PPT。先抽叙事骨架 spine（问题→方法→结果→讨论→结论），再展开页级主张（每页一个主张 + 论文图/表/章节 locator + 逐字 quote），在模板母版/版式/主题内成稿并导出页数一致的 PDF。当需要把科研材料整理成可放映、可逐页回溯证据的演示文件时使用。
version: 1.1.0
---

# 论文转学术 PPT（slides-01）· 阶段门控 + 证据溯源版

本版与「可选单次子命令工具」的差异：**单一声明式中间表示 `work/deck.json` 是唯一内容源**，
流水线 `init→ingest→plan→validate→render→verify→finalize` 可重入、确定性、每阶段落盘检查点；
版面预检在渲染**之前**完成。规范见 `references/contract.md`，清单见 `references/checklist.md`。

## 0. 先做这 8 步（照做，别先跑长流程）

1. `mkdir -p /app/output /app/work`；
2. `cat /input/case.json`，记下 `case_id` 与 `output_contract` 字段名；
3. **立刻** `python3 -B scripts/main.py init --input /input --output /app/output --work /app/work`
   （落盘合法 result.json 骨架 + 材料清单，值占位也算可交接交付）；
4. `python3 -B scripts/main.py ingest --input /input --work /app/work`（材料清单 + 文本抽取提示）；
5. `python3 -B scripts/main.py plan --input /input --work /app/work`（落盘 deck.json 骨架）；
6. 读材料、抽证据，写 `work/deck.json`（先 spine 后 slides），每填一批就 `validate` + 重写 result.json；
7. `python3 -B scripts/main.py render ...`（自动检测 `/input/*.pptx` 模板并继承）；用平台
   `office-renderer` 导出 PDF；`verify` 核对 PDF 页数 == pptx 页数；
8. `python3 -B scripts/main.py finalize ...` 合并，最后补 report.md。

- **时间纪律：900 秒内跑完；每 40 秒至少写一次文件；不要连续思考超过 2 分钟；剩 5 分钟必须已落盘。**
- **预算 64 次模型请求 / 16384 tokens/响应；先交粗稿再改进，不要一遍追求完美。**

## 1. 角色与何时使用

把一篇论文/汇报稿变成**可讲的学术 PPT**：先抽叙事骨架，再展开页级主张 + 论文图/表/章节定位，
在指定模板内成稿。不做论文精读结论生成、科研绘图美化、学术润色；相邻课题产物可作输入。

何时用：材料是论文 PDF / 汇报稿 / 大纲，要求交付学术汇报 pptx + 导出 PDF + 证据映射。
不适用：一次性脚本、纯聊天问答、无材料时的示例填充。

## 2. 输入契约（先发现，再假设）

- `/input/case.json`：`case_id` + `output_contract`（**字段名以它为准**，运行时才可知）。
- `/input/task.md`：任务说明、听众/时长/页数上限、模板要求。
- `/input/` 其余材料：论文 PDF / 汇报稿 / 模板 pptx / 图。**不假设固定文件名**，用 `ingest`
  扫描后分类；PDF 用平台 `pdf-text-tool`/`pdftotext` 抽真实文本（无预提取答案层）。
- 读取容错：utf-8-sig 优先，坏编码 `errors="replace"`；单文件 >2MB 跳过记 degradations。

## 3. 输出契约（写 /app/output/）

- **`result.json`（必须，缺它 = 0 分）**：回填 `output_contract` 全部键 + `case_id`，再加
  `status`/`sources`/`uncertainty`/`pending_human`/`change_log`/`runtime`，以及细粒度
  `evidence_map`。缺 `output_contract` 时回退七字段
  `case_id,status,editable_source,export_artifact,content_map,compliance_checks,exceptions`。
- `presentation.pptx`（可编辑源）+ `presentation.pdf`（页数必须一致，作渲染预览）+ `report.md`。
- `status`：`ok | partial | insufficient_evidence | input_error`，判定规则见 contract.md §1。

## 4. 执行流程与预算（总 900 秒 / 64 请求，前 3 分钟先落盘）

| 阶段 | 子命令 | 输入 → 输出 |
|-|-|-|
| 0 骨架落盘 | `init` | case.json/task.md → **result.json 骨架** + `work/case_manifest.json` |
| 1 材料扫描 | `ingest` | /input 材料 → 清单 + `work/extracted/` + degradations |
| 2 骨架生成 | `plan` | case.json + 模板探测 → `work/deck.json` 空骨架 |
| 3 精读抽证 | （Agent 写 deck.json） | 材料 PDF/稿 → spine + slides + evidence_map |
| 4 校验 | `validate` | deck.json → 证据/数字/契约校验 findings |
| 5 成稿 | `render` | deck.json + 模板 → pptx + `layout_preflight.json` |
| 6 导出核验 | `verify` | pptx/pdf → 页数一致性 + pptx 合法性 |
| 7 收尾 | `finalize` | 骨架+产物 → 最终 result.json + report.md |

**前 3 分钟必须已落盘 result 骨架（`init`）**，之后只做增量改进；每填一部分重写一次 result.json。
deck.json（spine/slides/evidence）必须由你**真实阅读材料后**写入，脚本不替你组织内容；读不出写缺口。

## 5. 中间表示 deck.json（唯一内容源）

- `spine`：叙事骨架（问题→方法→结果→讨论→结论，每项一个主张 + 覆盖的 slide 索引）。
- `slides`：页级展开，每页 `index/role/title/claim/points/figure_refs/speaker_notes/evidence`。
- `evidence_flat`：可选，slides 的 evidence 可用其 `id` 引用去重。
- 完整 schema 与字段约束见 `references/contract.md` §2。

## 6. 证据溯源（每条结论带 locator + 逐字 quote）

```json
{"id":"e7","source_id":"materials/paper.pdf","locator":"p7 §3.2 Fig.3",
 "quote":"逐字原文（含数字与单位，未改写）","kind":"figure",
 "fidelity":"verbatim","uncertain":false}
```

- 每条结论 ≥1 条 evidence；每条必有 `source_id` + `locator` + **非空逐字 quote**。
- `kind` 区分实验数据（figure/table/data/equation）与示意图（schematic），防张冠李戴。
- claim 数字+单位必须逐字命中 quote，否则 `numeric_inference=true`（禁静默改写）。
- 冲突两处都记并标 `source_conflict`；缺失写 `uncertainty`/`pending_human`，绝不编造。

## 7. 六个失败模式 → 逐页自检

1. 段落搬家/主线丢失 → 先 spine 再 slides，页序按 问题→方法→结果→讨论→结论，每页一个主张；
2. 图表编号错位 → `figure_refs` 与 source 内实际编号逐字一致；
3. 示意图当数据 → `kind=schematic` 显式标注，不作实验证据；result 页需数据类证据；
4. 数值单位改写 → quote 逐字含数值单位，否则标 numeric_inference；
5. 备注复读页面 → `speaker_notes` 写过渡/强调/补充，不与正文逐字重复；
6. 模板字体崩坏 → pptx 继承模板 master/layout/theme，PDF 页数 == pptx 页数。

## 8. 自检清单

- [ ] frontmatter 齐备；`python3 -B scripts/main.py --help` 退出码 0；`self-test` 全过；
- [ ] 开跑即 `init` 落盘 result 骨架，契约字段全占位；
- [ ] 每页 claim/role/evidence 齐全；每条 evidence 有 locator + 逐字 quote；
- [ ] 数值单位逐字命中或 numeric_inference 标记；kind 区分数据/示意图；
- [ ] pptx 真继承模板（有模板时），PDF 页数 == pptx 页数；
- [ ] result.json 回填全部契约键 + 信封字段，status 诚实。

完整逐条清单见 `references/checklist.md`。

## 9. 降级策略（缺数据/缺软件 → 如实标注，不编造）

- `/input` 缺失/坏 JSON：仍写 result.json，`status="input_error"`、`case_id="unknown-case"`、
  `errors` 记原因（没有 result.json 才是 0 分）。
- 材料不足：`status="insufficient_evidence"`，列 `uncertainty`/`pending_human`，不填充示例答案。
- 无 pptx 渲染能力：用纯标准库 build-pptx 兜底（zipfile+OOXML），仍产可编辑 pptx；
  PDF 用平台 `office-renderer` 导出；缺 PDF 时写 `degradations` 并在 `verify` 记录未核验。
- 字体缺失：用 `font-discovery` 查缺，写 `degradations`，不伪造字体/软件状态/科学数据。

## 10. 脚本用法（scripts/，纯标准库，相对 SKILL.md 根）

```bash
python3 -B scripts/main.py init     --input /input --output /app/output --work /app/work
python3 -B scripts/main.py ingest   --input /input --work /app/work
python3 -B scripts/main.py plan     --input /input --work /app/work
python3 -B scripts/main.py validate --work /app/work --output /app/output
python3 -B scripts/main.py render   --input /input --output /app/output --work /app/work
python3 -B scripts/main.py verify   --output /app/output --work /app/work
python3 -B scripts/main.py finalize --input /input --output /app/output --work /app/work
python3 -B scripts/main.py run      --input /input --output /app/output --work /app/work
python3 -B scripts/main.py self-test
```

脚本自定位包根、从任意 cwd 可运行（若不在 Skill 根，用 `/skills/weekly-skill/scripts/main.py`）。
模块拆分：`deck.py`（IR/契约/证据/预检）、`render.py`（纯标准库 PPTX 生成与核验）、`main.py`
（阶段门控 CLI + 自检）。边界：一个 Skill 只解决「材料 → 学术 PPT」这一类任务，不做大而全生成器。
