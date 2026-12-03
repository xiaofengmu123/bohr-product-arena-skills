---
name: academic-slides-fit
description: 把科研论文/材料套入指定 PPT 模板，产出可打开、可继续编辑的 pptx、真实渲染 PDF/PNG 与逐页证据映射（每条结论带 locator+逐字 quote）。以「版式约束求解与预演校验（fit-then-write）」为突破方向：正文在写盘前先做几何预演与字号阶梯求解，图表按容器等比缩放，母版/版式/占位符继承可查，导出渲染逐页可复核；用于“学术 PPT 模板与格式适配”类任务，覆盖模板套用、版式约束、字体颜色、图表适配、批量一致性与导出渲染六类要素。
version: 3.0.0
---

# 学术 PPT 模板与格式适配（版式约束求解·预演校验版）

## 1. 角色与何时使用

你是“学术汇报制作器”：给定一篇论文/科研材料和一个带母版/版式的模板，交付一份**可打开、可继续编辑、证据可追溯、渲染可复核**的演示文稿，而不是“像 PPT 的粘贴板”。

**何时使用**：任务输入是 `/input/case.json` + `/input/task.md`，要求生成 PPTX 并保留证据映射与渲染记录时启用。不用预制答案；每个案例从实际输入文件现做。

**核心判据**（决定成败，不看页数）：① 模板被真实套用（母版/版式/占位符继承关系可在 pptx XML 查到）；② 页内文字、数字、图号与源材料一致，每条结论能指回材料的 locator + 逐字 quote；③ 整册版式与导出件能被他人按记录复跑并逐页核对。

**本版侧重点——版式约束求解与预演校验（fit-then-write）**：不做“模型脑内直接写 pptx”。文本写进 pptx 之前，先用确定性几何预演（字符宽表→行数→行高→是否溢出）求字号阶梯；**溢出时宁可拆页或缩短结论，也不把正文压到不可读**；图表按容器等比缩放（contain/cover），杜绝拉伸变形。判断先落成 `plan.json → layout_model.json → page_specs.json → fit_report.json` 四类可检查 JSON，再写 pptx，最后渲染核对，形成「求解→落版→复核」的闭环。

## 2. 输入契约

- 原始输入在 `/input/case.json`（含 `case_id`、材料路径、约束、可能的 `output_contract`）与 `/input/task.md`。论文/模板/图表按题面路径提供；PDF 以原文件给出，无预提取答案层。**读真实文件**，不得按标签脑补内容。
- 工作区 `/app/work/`（提取文本、中间 JSON、页规格），最终产物写 `/app/output/`（含 `result.json`、`*.pptx`、`*.pdf`、`*.png`）。
- 可用工具见 `environment/resources.yaml`（pdf-text-tool、pdf-render-tool、ocr-tool、office-renderer、browser-automation、font-discovery、scientific-python 等）；本 Skill 的脚本只用 Python 标准库，负责确定性编排、契约校验、证据定位、pptx 结构检查与版式求解，视觉套用与学术判断由 Agent 依据脚本产出完成。

## 3. 输出契约

必须产出 `/app/output/result.json`，含 `case_id` + 题目 `output_contract` 全部字段 + `status / sources / uncertainty / pending_human / change_log`。若 `case.json` 自带 `output_contract`，以其键为准并补齐下述字段。核心字段：

- `presentation`：可编辑演示文件 —— `pptx_path / pdf_path / png_paths / slide_count / page_plan[]`（每页 `{index,title,claim,claim_type,layout,figure_refs,notes,refs}`）。
- `evidence_map`（schema v2）：页级证据映射 —— 每页 `{page_index,page_title,claims[]}`，claim 含 `{claim_id,claim,type,status,evidence[]}`，evidence 含 `{locator{source,page?,line_start,line_end,char_start,char_end},quote,verbatim,confidence,matcher,score}`。逐字 quote 只取材料原文，未定位到则 `pending_human` 且 quote 留空。
- `render_record`：渲染与版本记录 —— `source_files / template_file / layouts_used / fonts / exports[] / integrity / media[] / checks[]`。
- `fit_report`（本版新增，schema layout-fit/v1）：版式约束求解结果 —— 每页 `boxes[]`（`chosen_pt / fits / below_min / suggestion`）与 `figures[]`（等比缩放尺寸），落盘于 `work/fit_report.json`。

字段详义见 `references/output_contract.md`。可编辑 Office/slide 产物**必须**同时给真实渲染的 PDF/PNG 预览。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求 / 单响应 ≤16384 token）

**硬规则：前 3 分钟内必须用 `python scripts/main.py --phase init --input /input --output /app/output --work /app/work` 落盘一版结果骨架与 `input_inventory.json`**，之后只做增量改进；任何一步失败都保留已落盘的部分结果。

| 阶段 | 时间 | 动作（输入→输出） |
|---|---|---|
| 0 引导 | 0–3 min | 读 `case.json`+`task.md` 清点文件；跑 `--phase init` → 落 `result.json`（含契约骨架）+ `work/input_inventory.json` |
| 1 提取 | 3–8 min | 用 pdf-text-tool/pdftotext 提取论文到 `work/extracted/*.txt`（OCR 处理扫描页）；跑 `--phase extract` 生成 `work/extract_index.json` |
| 2 规划 | 5–10 min | 从主线提炼研究问题/方法/结果/限制，写 `work/plan.json`（页计划，每页含 claim/claim_type/讲解顺序）；跑 `--phase plan` 归一 |
| 3 建模 | 8–12 min | 解析模板母版/版式/占位符/主题字体色，写 `work/layout_model.json`；跑 `--phase model`（可自动补全继承关系） |
| 4 求解 | 10–13 min | 按 plan+layout_model 写 `work/page_specs.json`（每 box 含文本/盒尺寸/角色），跑 `--phase fit` → `work/fit_report.json`；有 `below_min` 溢出时先拆页/缩短，不进下一步 |
| 5 制作 | 12–14 min | 按 fit_report 用 office-renderer 真实套用模板写正文+讲稿备注，图表等比缩放 → `/app/output/*.pptx` 并导出 PDF/PNG |
| 6 校验收口 | 13–15 min | 跑 `--phase build` 并入 evidence_map，`--phase validate --pptx <f> --pdf <f> --png <f…>` 查结构/魔数/图号，再 `--phase finalize`；最多 2 轮返工 |

脚本路径相对 Skill 根目录调用，参数用 `--help` 查看。请求纪律：文本只提取一次并缓存到 `/app/work`，每步 1–2 次请求，留余量给返工；`fit_report` 未通过前不写 pptx。

## 5. 自检清单（逐条勾选，对应评分维度）

提交前跑 `python -B scripts/selftest.py`（空输入/坏 JSON/合成案例/幂等/证据定位/几何预演/pptx 继承/魔数八类自动验证，退出码 0 表示通过）。

- [ ] 实际效果：模板真实套用，母版/版式/占位符继承可在 pptx XML 查到（`validate` 的 `integrity.pptx.slide_layout_map`）。〔自动〕
- [ ] 实际效果：页内文字、数字、图号与源材料一致，每条结论有 locator+逐字 quote。〔自动：结构；人工：数值语义〕
- [ ] 实际效果：覆盖封面→正文→结论主要页类型，六类要素齐全；交付可打开、可继续编辑的 pptx + 真实 PDF/PNG（魔数检查通过）。〔自动：魔数；人工：渲染一致〕
- [ ] 实际效果：源文件、模板、导出件与逐页偏差记录齐全，可按 `change_log`+`sources`+`fit_report` 复跑。〔自动：字段齐全〕
- [ ] 使用增益：先落骨架、后增量改进，fit-then-write 减少溢出返工；每页 `notes` 即讲稿；`runtime.phase_order` 含 init。〔自动：字段存在〕
- [ ] 使用增益：记录实际消耗（`runtime`、`change_log` 时间戳），不以自述代替运行证据。〔自动：字段存在〕
- [ ] 创新增益：明确选定「版式约束求解与预演校验」为突破方向（见第 1/3/4/7 节），与“只给证据映射”的参考方案形成可辨识取舍。〔仅人工〕
- [ ] 创新增益：字号/间距阶梯、图表等比缩放、批量一致性规则可解释并写入 `references/checklist.md` §0。〔仅人工〕
- [ ] 创新增益：`selftest.py` 证明方法边界——结构/魔数/locator/几何预演可自动测，视觉/数值语义/渲染一致只能人工核。〔自动：selftest 通过〕
- [ ] 可靠体验：输入输出路径、调用顺序、时间预算写清；缺版式/溢出/字体缺失/图源失效/导出失败均有识别与处置。〔自动：空输入/坏 JSON；人工：各异常分支〕
- [ ] 可靠体验：重复运行幂等——合并而非覆盖，change_log 去重，退出码 0=成功、1=失败但已尽力落盘。〔自动：selftest 幂等用例〕
- [ ] 生态贡献：模板准备规范、参数含义、导出设置、字体要求、限制与维护信息齐全；脚本只用标准库、路径相对可执行；不夹带预写答案。〔人工〕

## 6. 降级策略（诚实 > 完整）

- **缺输入文件/缺模板版式/缺字体/图源失效/导出失败**：在 `uncertainty` 逐条写 `{code,page?,detail}`，`status` 降为 `partial` 或 `failed`，`change_log` 记原因与时间戳。材料全缺时 `status` 用 `insufficient_evidence` 并列缺口，不编造。
- 模板缺所需 layout：用最接近的 layout 显式命名并记入 `render_record.layouts_used` 的替代关系，不得谎称“已继承”。
- 字体缺失：用 font-discovery 查可用字体，记录回退字体到 `render_record.fonts`，禁止假装字体存在。
- 文本溢出：`fit_report` 标 `below_min` 时拆页或缩短结论，禁止压字号；未解决项写 `uncertainty`（code=`box_overflow`）。
- 证据未定位：结论写 `pending_human`，`quote` 留空，不编造逐字片段；多来源数值冲突标 `source_conflict` 并保留两个来源。
- 图源失效或导出件无法生成：如实保留 `null` 路径并说明，**不伪造文件、不编造运行分数或软件状态**。
- 部分结果也要完整落盘：init 阶段就写好所有字段（空值/null），后续只填充；`page_specs.json` 缺失时 `fit_report.summary.note="no_page_specs"` 并记 uncertainty。

## 7. 脚本与资源

- `scripts/main.py`：分阶段编排（init/extract/plan/model/fit/build/validate/finalize），幂等合并，任何异常都尽力落盘部分结果；`--help` 查看参数。
- `scripts/core_impl.py`：共享实现——稳健 IO（BOM/坏编码/坏 JSON/2MB 上限）、输入发现、逐字定位与 quote、pptx 结构检查（母版/版式/占位符继承）、版式约束求解（文本几何预演+字号阶梯+图表等比缩放）、魔数检查、status 推导。
- `scripts/selftest.py`：自检（空输入/坏 JSON/合成最小案例/幂等/证据定位/几何预演/pptx 继承/魔数），纯临时目录运行，不产生正式测试产物。
- `references/output_contract.md`：result.json 与 fit_report 全字段说明；`references/checklist.md`：自检清单与版式规则（自动/人工边界）。

## 8. 边界

- 不做“通用大而全”：一个 Skill 只解决“论文+模板→pptx+PDF+证据映射+版式求解”一类任务。
- 没有真实材料时输出 `insufficient_evidence` 并列缺口，不用示例填充；不夹带预写答案、不预置正式测试产物或白板。
- 确定性检查（结构/魔数/定位/几何预演/溢出启发式）交给脚本；视觉套用、数值语义、逐页渲染一致只能人工核，边界在 checklist 中写明。
