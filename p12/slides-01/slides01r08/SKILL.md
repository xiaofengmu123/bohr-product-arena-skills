---
name: slides-01
description: 论文转学术 PPT（slides-01）Skill：以证据溯源与评分维度对齐为核心，把论文/汇报稿组织成主线成立、页级可讲、图表编号可回溯、可在模板内编辑并导出页数一致 PDF 的学术演示。当需要把科研论文或汇报稿转换成可放映、可逐页核验证据、可复跑的 PPT 时使用。
version: 1.1.0
---

# 论文转学术 PPT（slides-01）· 证据溯源 + 评分维度对齐版

## 0. 先做这 8 步（照做，别先跑长流程）

1. `mkdir -p /app/output /app/work`；
2. `cat /input/case.json`，记下 `case_id` 与 `output_contract` 字段名；
3. **立刻** `python3 -B scripts/main.py scaffold --input /input --output /app/output` 落盘一版合法 partial 结果骨架；
4. `python3 -B scripts/main.py inspect --input /input` 扫描材料清单（PDF/模板/图，不假设文件名）；
5. 用平台 `pdf-text-tool`/`pdftotext` 抽真实文本 → 写 `work/draft.json`，每填一部分就 `scaffold`+`finalize` 增量重写 result.json；
6. `python3 -B scripts/main.py build-pptx --draft work/draft.json --out /app/output/presentation.pptx [--template <模板>]`；
7. 用 `office-renderer` 导出 `presentation.pdf`，`python3 -B scripts/main.py pdf-pages --pdf ...` 核对页数 == pptx 页数；
8. `python3 -B scripts/main.py finalize ...` 合并写回，最后补 `report.md`。

- **时间纪律：总 900 秒 / 64 次模型请求 / 16384 tokens·响应；每 40 秒至少写一次文件；连续思考 ≤2 分钟；剩 5 分钟必须已落盘。**
- **先交粗稿再改进，不要一遍求完美。**

## 1. 角色与何时使用

把一篇论文/汇报稿变成**可讲的学术 PPT**：先出页级计划（每页一个主张 + 论文图/表/章节定位），
再在指定模板内成稿并导出页数一致的 PDF。**不做**论文精读结论生成、科研绘图美化、学术润色；
相邻课题产物可作输入，本 Skill 只负责「论文内容如何变成可讲、可核验、可编辑的演示」。

何时用：材料是论文 PDF / 汇报稿 / 大纲，要求交付学术汇报 pptx + 导出 PDF + 页级证据映射。
不适用：一次性脚本、纯聊天问答、无材料时的示例填充。

## 2. 输入契约（先发现，再假设）

- `/input/case.json`：`case_id` + `output_contract`（**字段名以它为准**，运行时才可知）。
- `/input/task.md`：任务说明、听众/时长/页数上限、模板要求。
- `/input/` 其余材料：论文 PDF / 汇报稿 / 模板 pptx / 图。**不假设固定文件名**，用 `inspect`
  发现后分类；PDF 用 `pdf-text-tool`/`pdftotext` 抽**真实文本**（无预提取答案层，不按标签补造）。
- 读取容错：`utf-8-sig` 优先，坏编码 `errors="replace"`；单文件 >2MB 跳过记 `degradations`。

## 3. 输出契约（写 /app/output/）

- **`result.json`（必须，缺它 = 0 分）**：回填 `output_contract` 全部键 + `case_id`，再加
  `status` / `sources` / `uncertainty` / `pending_human` / `change_log` / `runtime` /
  `evidence_map` / `errors` / `degradations` / `exceptions`。
  缺 `output_contract` 时回退七字段 `case_id,status,editable_source,export_artifact,content_map,compliance_checks,exceptions`。
- `presentation.pptx`（可编辑源）+ `presentation.pdf`（页数必须一致，渲染预览）+ `report.md`。
- `status`：`ok | partial | insufficient_evidence | input_error`。详见 `references/contract.md`。

## 4. 执行流程与预算（总 900 秒 / 64 请求，前 3 分钟先落盘）

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架落盘 | 0–3 min | ≤6 | case.json/task.md → **result.json 骨架** + 材料清单 |
| 1 精读抽证 | 3–8 min | ≤24 | 材料 PDF/稿 → `work/draft.json`（页级计划 + evidence_map） |
| 2 成稿导出 | 8–12 min | ≤24 | draft.json + 模板 → pptx + 页数一致 PDF + 预览自检 |
| 3 收尾复核 | 12–15 min | ≤10 | 骨架+产物 → 最终 result.json + report.md |

**前 3 分钟必须已落盘 result 骨架（`scaffold`），之后只做增量改进**；每填一部分重写一次
result.json。draft.json 内容（每页主张/证据/取舍）必须由你**真实阅读材料后**写入，脚本不替你
组织内容；读不出写缺口，禁止占位空文件。

## 5. 证据溯源（每条结论带 locator + 逐字 quote）

`evidence_map` 细粒度结构（完整规范见 `references/contract.md`）：

```json
{"page_id":3,"role":"result","claim":"一句话主张","numeric_inference":false,
 "evidence":[{"source_id":"materials/paper.pdf","locator":"p7 §3.2 Fig.3",
   "quote":"逐字原文（含数字与单位，未改写）","kind":"figure|table|data|schematic|…",
   "fidelity":"verbatim|paraphrase|numeric_inference|inference","uncertain":false}]}
```

- 每条结论 ≥1 条 evidence；每条必有 `source_id` + `locator` + **非空逐字 quote**。
- `kind` 区分实验数据（figure/table/data）与示意图（schematic），防张冠李戴。
- claim 中的数字+单位必须逐字命中 quote，否则 `numeric_inference=true`（禁静默改写）。
- 冲突两处都记并标 `source_conflict`；缺失写 `uncertainty`/`pending_human`，绝不编造。

## 6. 评分维度对齐（本版变体重点：把题目评分维度逐条映射到流程与自检项）

| 评分维度(分值) | 考察内容 | 本 Skill 流程落点 | 对应自检项 |
|-|-|-|-|
| 实际效果 40 | 主线/正确性/完整性/可核验 | 页序=问题→方法→结果→讨论→结论；每页一主张挂证据；模板继承；PDF 页数一致 | D/E/G/I |
| 使用增益 25 | 质量/效率/可验证 | 900s+64 请求预算；先骨架后增量；确定性布局，同输入复跑一致 | C/I |
| 创新增益 15 | 新能力/方法/证据 | 页级 evidence_map(locator+quote+kind)；notes 与正文分离；真继承 master/layout/theme | E/F/G |
| 可靠体验 10 | 触发/稳定性/异常 | scaffold 兜底、坏 JSON 降级、模板失败回退空白 deck、页数超限告警 | B/H |
| 生态贡献 10 | 文档/复用/分享 | SKILL.md+references+最小调用示例+复跑步骤，资源他人可复用 | A/I |

## 7. 六个失败模式 → 逐页自检

1. 段落搬家/主线丢失 → 页序按 问题→方法→结果→讨论→结论，每页一个主张；
2. 图表编号错位 → `figure_refs` 与 source 内实际编号逐字一致；
3. 示意图当数据 → `kind=schematic` 显式标注，不作实验证据；
4. 数值单位改写 → quote 逐字含数值单位，否则标 `numeric_inference`；
5. 备注复读页面 → `speaker_notes` 写过渡/强调/补充，不与正文逐字重复；
6. 模板字体崩坏 → pptx 继承模板 master/layout/theme，PDF 页数 == pptx 页数。

## 8. 降级策略（缺数据/缺软件 → 如实标注，不编造）

- `/input` 缺失/坏 JSON：仍写 result.json，`status="input_error"`、`case_id="unknown-case"`、
  `errors` 记原因（**没有 result.json 才是 0 分**）。
- 材料不足：`status="insufficient_evidence"`，列 `uncertainty`/`pending_human`，不填充示例答案。
- 无 pptx 渲染能力：用 `pdf-render-tool` 生成真实 PNG 预览替代 PDF，写 `exceptions`/`degradations`；
  `editable_source` 仍指向真实 pptx（本 Skill 纯标准库 build-pptx 兜底）。
- 模板缺失/继承失败：回退最小合法空白 deck 并写 `degradations`，不伪造模板/字体/软件状态。

## 9. 脚本用法（scripts/，纯标准库，路径相对 SKILL.md 所在根）

```bash
python3 -B scripts/main.py inspect   --input /input
python3 -B scripts/main.py scaffold  --input /input --output /app/output
python3 -B scripts/main.py validate  --draft work/draft.json [--result /app/output/result.json]
python3 -B scripts/main.py build-pptx --draft work/draft.json \
        --out /app/output/presentation.pptx [--template /input/template.pptx]
python3 -B scripts/main.py pdf-pages --pdf /app/output/presentation.pdf
python3 -B scripts/main.py finalize  --input /input --output /app/output \
        --draft work/draft.json --pptx /app/output/presentation.pptx --pdf /app/output/presentation.pdf
python3 -B scripts/selftest.py
```

脚本自定位包根，从任意 cwd 均可运行；`core_impl.py` 承载契约发现/证据校验/纯标准库 PPTX 生成。
边界：一个 Skill 只解决「材料 → 学术 PPT」这一类任务，不做大而全的通用生成器。

## 10. 自检清单（交付前逐条勾选，完整版见 references/checklist.md）

- [ ] frontmatter 齐备，`scripts/main.py --help` 退出码 0，`selftest.py` 全过；
- [ ] 开跑即 scaffold 落盘 result 骨架，契约字段全占位；
- [ ] 每页 claim/role/evidence 齐全；每条 evidence 有 locator + 逐字 quote；
- [ ] 数值单位逐字命中或 numeric_inference 标记；kind 区分数据/示意图；
- [ ] pptx 真继承模板（有模板时），PDF 页数 == pptx 页数；
- [ ] result.json 回填全部契约键 + 信封字段，status 诚实。
