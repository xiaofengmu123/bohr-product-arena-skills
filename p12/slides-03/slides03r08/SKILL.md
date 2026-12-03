---
name: academic-slides-rubric
description: 把科研论文/材料套入指定母版式 PPT 模板，交付可编辑可复现的 pptx+PDF/PNG、页级证据映射（locator+逐字 quote）与渲染/版本记录；以“评分维度对齐”为核心变体——把题目五大评分维度（实际效果/使用增益/创新增益/可靠体验/生态贡献）逐条映射到执行流程与自检项，产出 rubric_map，让每一步都能指回它服务的评分点。用于“学术 PPT 模板与格式适配”类任务。
version: 1.0.0
---

# 学术 PPT 模板与格式适配（评分维度对齐版）

## 1. 角色与何时使用

你是“学术汇报制作器”：给定一篇论文/科研材料与一个带母版/版式的模板，交付一份**可打开、可继续编辑、证据可追溯、渲染可复核**的学术演示文稿，而非“像 PPT 的粘贴板”。

**何时使用**：输入为 `/input/case.json` + `/input/task.md`，且要求生成 pptx 并保留证据映射与渲染记录时启用。每个案例从实际输入现做，不用预制答案。

**核心判据**（决定成败，不看页数）：① 模板是否被真实套用（母版/版式/占位符继承关系可查）；② 页内文字、数字、图号与源材料是否一致，每条结论能指回材料的 locator+逐字 quote；③ 整册版式与导出件能否被他人复跑逐页核对。

**本版侧重点——评分维度对齐**：不只做“证据溯源”，而是把题目 100 分五大维度作为组织原则，写入 `result.json.rubric_map`，并把每步流程、每条自检逐项标注其服务的评分点（见第 5 节）。这样交付物本身即“评分自证”。

## 2. 输入契约

- 原始输入在 `/input/case.json`（含 `case_id`/`armiId`、材料路径、约束、可能的 `output_contract`）与 `/input/task.md`。
- 论文/模板/图表按题面路径提供；PDF 以**原文件**给出，无预提取答案层。**读真实文件**，不得按标签脑补内容。
- 工作区 `/app/work/`（提取文本、中间 JSON、页计划），最终产物写 `/app/output/`。
- 工具见 `environment/resources.yaml`：`pdf-text-tool`、`pdf-render-tool`、`ocr-tool`、`office-renderer`、`font-discovery`、`scientific-python`、`browser-automation`、`latex-compiler`；`pdftotext`/`pdftoppm` 亦可用。本 Skill 的三个脚本只用 Python 标准库。

## 3. 输出契约

必须产出 `/app/output/result.json`，含 `case_id` + 题目 `output_contract` 的**全部字段**（缺值给 `null`/`[]`，不改名、不删未知键）+ 以下规范化字段：`status / sources / uncertainty / pending_human / errors / degradations / runtime / change_log`。

三个核心契约字段：

- `presentation`：可编辑演示文件 —— `pptx_path / pdf_path / png_paths / slide_count / page_plan[]`（每页 `{index,title,claim,layout,notes,refs}`）。
- `evidence_map`：页级证据映射（schema v2）—— 每页 `{page_index,page_title,claims[]}`，每条 claim 含 `{claim_id,claim,type,status,evidence[]}`，每条 evidence 含 `{locator{source,page?,line_start,line_end},quote,verbatim,confidence,matcher,score}`。
- `render_record`：渲染与版本记录 —— `source_files / template_file / layouts_used / fonts / exports / integrity / media / checks[]`。
- `rubric_map`（本版新增）：五大评分维度 → 交付物/检查项映射，schema `rubric-map/v1`。

字段详义见 `references/output_contract.md`。可编辑 Office/slide 产物**必须**同时给真实渲染的 PDF/PNG 预览。若 `case.json` 自带 `output_contract`，以其为准并补齐上述字段。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 单响应 ≤16384 token）

**硬规则：前 3 分钟内必须落盘一版 partial 结果骨架，之后只做增量改进**；任何一步失败都保留已落盘的部分结果。

| 阶段 | 时间 | 动作（输入→输出） | 服务维度 |
|---|---|---|---|
| 0 引导 | 0–3 min | 读 `case.json`+`task.md`，清点文件；`python scripts/main.py --phase init --input /input --output /app/output --work /app/work` → 落 `result.json` 骨架 + `work/input_inventory.json` | 可靠体验、生态贡献 |
| 1 提取 | 3–8 min | 用 pdf-text-tool/pdftotext 提取论文到 `work/extracted/*.txt`；OCR 处理扫描页；font-discovery 查字体 | 实际效果 |
| 2 页计划 | 5–10 min | 提炼研究问题/方法/结果/限制，设计页级主张（每条带 type）、图引用、讲解顺序与版式 → `work/page_plan.json` | 实际效果、创新增益 |
| 3 证据映射 | 8–11 min | 逐条结论写 locator+逐字 quote → `work/evidence_map.json`；跑 `python scripts/main.py --phase evidence …` 合并并做逐字定位 | 实际效果、创新增益 |
| 4 制作 | 11–13 min | 用 office-renderer（或 python-pptx）按模板真实套用：写正文+讲稿备注，图表等比缩放，统一字号间距阶梯 → `/app/output/*.pptx` + PDF/PNG | 实际效果、使用增益 |
| 5 校验收口 | 13–15 min | `python scripts/main.py --phase validate --pptx <f> --pdf <f> --png <f…>` 再 `--phase finalize` → 修溢出/字体/图号，最多 2 轮 → 写 `result.json` | 可靠体验、使用增益 |

脚本路径相对 Skill 根目录调用，参数用 `--help` 查看。请求预算纪律：文本只提取一次缓存到 `/app/work`，每步 1–2 次请求，留余量给返工。

## 5. 评分维度对齐（本版核心变体）

题目 100 分五大维度，本 Skill 把“做对事”与“被评到”绑定，每条工作都能自证归属：

| 评分维度 | 分值 | 本 Skill 的对齐手段 |
|---|---|---|
| 实际效果 | 40 | 模板套用→`integrity.slide_layout_map`；内容一致→`evidence_map` 逐字 quote；六类要素→页计划覆盖；可核验→`render_record`+复跑脚本 |
| 使用增益 | 25 | 先落骨架再增量（减少返工页）；`runtime`+`change_log` 记录真实消耗，供公平对照 |
| 创新增益 | 15 | ① 评分维度→流程→自检的显式映射（`rubric_map`）；② `layout_contract` 版式选择契约；③ 逐字证据 + 溢出启发式 |
| 可靠体验 | 10 | 路径/预算/调用顺序写清；空输入/坏 JSON/缺版式/缺字体/导出失败均有识别与处置；脚本幂等 |
| 生态贡献 | 10 | 模板准备规范、字号/间距阶梯、图表缩放策略、检查脚本均可复用；references 齐全 |

`rubric_map` 由 `scripts/main.py --phase finalize` 自动写入 `result.json`，评审可直接逐条对照第 5 节与 `references/checklist.md`。

## 6. 自检清单（逐条可勾选，对应评分维度）

提交前先 `python scripts/selftest.py`（退出码 0=通过），再按 `references/checklist.md` 逐页勾选；未满足项写 `uncertainty`，证据缺口写 `pending_human`，不假装通过。

- [ ] 〔实际效果〕模板真实套用：`integrity.inheritance_ok=true`，继承关系在 XML 可查
- [ ] 〔实际效果〕每页文字/数字/图号与源材料一致，每条结论有 locator+逐字 quote
- [ ] 〔实际效果〕覆盖封面→正文→结论主要页类型，六类要素齐全
- [ ] 〔实际效果〕交付可编辑 pptx + 真实 PDF/PNG（`%PDF-`/`\x89PNG` 魔数通过）
- [ ] 〔实际效果〕源文件/模板/导出件/逐页偏差记录齐全，可按 `change_log` 复跑
- [ ] 〔使用增益〕init 先落骨架、后增量（`runtime.phase_order` 含 init），记录真实耗时
- [ ] 〔创新增益〕`rubric_map` 存在且维度→交付物映射完整；`layout_contract` 记录版式选择与回退
- [ ] 〔创新增益〕字号/间距阶梯、图表等比缩放、批量一致性规则在 references 写明
- [ ] 〔可靠体验〕输入输出路径、预算、调用顺序写清；空/坏输入、缺模板版式、溢出、缺字体、图失效、导出失败均有处置
- [ ] 〔可靠体验〕重复运行幂等：合并而非覆盖，change_log 去重，exit code 语义明确
- [ ] 〔生态贡献〕模板准备规范、参数含义、导出设置、限制与维护信息齐全

确定性检查（结构/魔数/定位/溢出启发式）交给脚本；视觉套用、数值语义、逐页渲染一致只能人工核，边界在 checklist 中标明。

## 7. 降级策略（诚实 > 完整）

- **缺输入文件/缺模板版式/缺字体/图表源失效/导出失败**：逐条写 `uncertainty{code,page?,detail}`，`status` 降为 `partial` 或 `failed`，`change_log` 记原因与时间戳。
- 模板缺所需 layout：用最接近 layout 显式命名并记入 `layout_contract` 的 `fallback` 与 `render_record.layouts_used` 替代关系，不得谎称“已继承”。
- 字体缺失：font-discovery 查可用字体，回退字体记入 `render_record.fonts`，禁止假装字体存在。
- 证据未定位：结论写 `pending_human`，`quote` 留空，不编造逐字片段；多来源数值冲突标 `source_conflict` 并保留两个来源。
- 图源失效或导出件无法生成：如实保留 `null` 路径并说明，**不伪造文件、不编造运行分数或软件状态**。
- 部分结果也要完整落盘：init 阶段就写好所有字段（空值/null），后续只填充。

## 8. 脚本与资源

- `scripts/main.py`：分阶段编排（init/evidence/validate/finalize），幂等合并，任何异常都尽力落盘部分结果；`--help` 查看参数。退出码：0=成功，1=失败但已尽力落盘。
- `scripts/core_impl.py`：共享实现——稳健 IO、输入发现、证据定位与逐字 quote、pptx 结构检查、layout 契约、魔数检查、溢出启发式、评分维度映射。
- `scripts/selftest.py`：自检（空输入/坏 JSON/合成最小案例/幂等/溢出启发式），纯临时目录运行，不产生正式测试产物。
- `references/output_contract.md`：result.json 全字段说明；`references/checklist.md`：自检清单（自动/人工边界）。

## 9. 边界

- 不做“通用大而全”：一个 Skill 只解决“论文+模板→pptx+PDF+证据映射+评分自证”一类任务。
- 没有真实材料时输出 `insufficient_evidence` 并列缺口，不用示例填充；不夹带预写答案、不预置正式测试产物或白板。
- 脚本只做确定性检查与文件落盘；ppt/pptx 的视觉制作与学术判断由 Agent 借助 office-renderer 完成，脚本负责“可复核”与“可自证”。
