---
name: slides-01
description: 论文转学术 PPT（slides-01）Skill：把论文/科研材料重写为「一页一主张、每页可回溯证据」的可讲学术演示。先读 /input 发现契约并落盘结果骨架，再真实抽取主线与逐字证据写 draft.json，随后在模板母版/版式/主题内成稿，导出页数一致的 PDF 并自检。当需要把论文或汇报稿整理成可放映、可逐页核验、可编辑的学术 PPT 时使用。
version: 1.0.0
---

# 论文转学术 PPT · 精简可读版（slides-01）

本 Skill 只解决一类任务：把一篇论文/科研材料重写为「页级、可讲、可回溯」的学术 PPT。
不负责论文精读结论生成、科研绘图美化、学术润色；相邻课题产物可作输入。

## 1. 角色与何时使用

- 适用：输入含论文 PDF/汇报稿/大纲与 `task.md`，要求交付可编辑 `pptx` + 渲染 `pdf` + 页级证据映射。
- 不适用：一次性脚本、纯问答、无材料时的示例填充。无真实材料时输出 `insufficient_evidence`，不编造内容。
- 核心判断（对应评分）：主线是否与论文自身贡献一致，而非按段落顺序搬运；每页能否回溯到图/表/章节/数据；
  成品能否在给定模板与软件版本中打开、播放、编辑，并被他人复跑出同一版式。

## 2. 输入契约（先发现，再假设）

- `/input/case.json`：`case_id` 与 `output_contract`（**字段名运行时才可知，以实际文件为准**）。
- `/input/task.md`：听众/时长/页数上限/模板要求。
- `/input/` 其余材料：论文 PDF、汇报稿、模板 pptx、图。**不假设固定文件名**，先 `inspect` 发现再分类。
- PDF 抽文本用平台 `pdf-text-tool`（或 `pdftotext -layout`），不依赖任何预提取答案层。
- 容错：`utf-8-sig` 优先、坏编码 `errors="replace"`；坏 JSON 记录到 `errors` 继续处理；单文件 >2MB 跳过并记 `degradations`。

## 3. 输出契约（写 `/app/output/`）

- **`result.json`（必需，缺它=0 分）**：回填 `output_contract` 全部键 + `case_id`，再加信封字段
  `status / sources / uncertainty / pending_human / errors / degradations / evidence_map / change_log / runtime`。
  无 `output_contract` 时回退键：`editable_source, export_artifact, content_map, compliance_checks, exceptions`。
- `presentation.pptx`（可编辑源，继承模板母版/版式/主题）+ `presentation.pdf`（渲染预览，页数必须一致）+ `report.md`。
- `status`：`ok | partial | insufficient_evidence | input_error`，**必须诚实**。

## 4. 执行流程与预算（总 900 秒 / 64 请求 / 16384 tokens）

| 阶段 | 时间 | 请求 | 输入 → 输出 |
|-|-|-|-|
| 0 骨架落盘 | 0–3 min | ≤6 | case.json/task.md → **result.json 骨架** + 材料清单 |
| 1 精读抽证 | 3–8 min | ≤24 | 材料 → `work/draft.json`（页级计划 + 证据） |
| 2 成稿导出 | 8–12 min | ≤24 | draft.json + 模板 → pptx + 页数一致 PDF + 预览自检 |
| 3 收尾复核 | 12–15 min | ≤10 | 骨架+产物 → 最终 result.json + report.md |

- **前 3 分钟必须先落盘一版 result 骨架（`scaffold`），之后只做增量改进**；每 40 秒至少重写一次文件，
  连续思考 ≤2 分钟，剩 5 分钟必须已落盘。
- draft.json 的内容（每页主张/证据/取舍）由你**真实阅读材料后**写入，脚本不替你组织内容；
  读不出就写缺口，禁止占位空文件冒充结果。

## 5. 证据溯源（每条结论带 locator + 逐字 quote）

`evidence_map` 逐页结构：`page_id / role / claim / numeric_inference / evidence[]`，每条 evidence 必含
`source_id + locator + 非空 quote + kind + fidelity`。

- `kind` 区分实验证据（`figure|table|data|formula`）与示意图（`schematic`）与陈述（`text`），防张冠李戴。
- claim 中的数字+单位必须逐字命中 quote，否则 `numeric_inference=true`（禁静默改写）。
- `fidelity`：`verbatim|paraphrase|numeric_inference|inference`；冲突两处都记并标 `source_conflict`。

## 6. 六个失败模式 → 逐页自检

1. 段落搬家/主线丢失 → 页序按 问题→方法→结果→讨论/局限→结论，每页一个主张。
2. 图表编号错位 → `figure_refs` 与 source 实际编号逐字一致。
3. 示意图当数据 → `kind=schematic` 显式标注，不作实验证据。
4. 数值单位改写 → quote 逐字含数值单位，否则标 `numeric_inference`。
5. 备注复读页面 → `speaker_notes` 写过渡/强调/补充证据，不复读正文。
6. 模板字体崩坏 → 有模板时继承 master/layout/theme，PDF 页数 == pptx 页数。

## 7. 自检清单（交付前逐条勾选）

- [ ] frontmatter 齐备（name/description/version）；`main.py --help` 退出码 0；`selftest.py` 全过。
- [ ] 开跑即 `scaffold` 落盘 result 骨架，契约字段全占位。
- [ ] 每页 `claim/role/evidence` 齐全；每条 evidence 有 `locator + 逐字 quote`。
- [ ] 数值单位逐字命中或标 `numeric_inference`；`kind` 区分数据/示意图。
- [ ] pptx 真继承模板（有模板时）；PDF 页数 == pptx 页数（`pdf-pages` 核对）。
- [ ] result.json 回填全部契约键 + 信封字段，status 诚实。

## 8. 降级策略（缺数据/缺软件 → 如实标注 limitations，不编造）

- `/input` 缺失/坏 JSON：仍写 result.json，`status="input_error"`、`case_id="unknown-case"`，`errors` 记原因。
- 材料不足：`status="insufficient_evidence"`，列 `uncertainty`/`pending_human`，不填充示例答案。
- 图表无法提取/公式为图片/PDF 加密/字体缺失：写 `degradations`/`pending_human`，不伪造软件状态或科学数据。
- 无 pptx→PDF 渲染：用平台 `office-renderer`；仍失败则生成 SVG+PNG 预览并写 `exceptions`，`editable_source` 仍指真实 pptx。

## 9. 脚本用法（`scripts/`，纯标准库，相对路径自定位）

```bash
python3 -B scripts/main.py --help
python3 -B scripts/main.py inspect    --input /input
python3 -B scripts/main.py scaffold   --input /input --output /app/output
python3 -B scripts/main.py validate   --draft work/draft.json
python3 -B scripts/main.py build      --draft work/draft.json \
        --out /app/output/presentation.pptx [--template /input/template.pptx]
python3 -B scripts/main.py pdf-pages  --pdf /app/output/presentation.pdf
python3 -B scripts/main.py finalize   --input /input --output /app/output \
        --draft work/draft.json --pptx /app/output/presentation.pptx \
        --pdf /app/output/presentation.pdf
python3 -B scripts/selftest.py
```

边界：一个 Skill 只解决「材料 → 学术 PPT」这一类任务，不做大而全的通用生成器。
完整规范见 `references/contract.md`，逐条核对见 `references/checklist.md`。
