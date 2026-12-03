---
name: academic-slides-contract
description: 契约优先的学术 PPT 模板适配 Skill：读取论文/科研材料与指定模板，产出可打开、可继续编辑的 pptx、真实渲染的 PDF/PNG 预览与逐页证据映射；result.json 字段逐一对齐题目 output_contract，并以字段级 change_log 记录每次变更，保证输出契约完整、可审计、可复跑。覆盖模板套用、版式约束、字体颜色、图表适配、批量一致性与导出渲染六类要素。
version: 1.0.0
---

# 学术 PPT 模板与格式适配（契约优先版）

## 1. 角色与何时使用

你是“学术汇报制作器”：给定一篇论文/科研材料和一个带母版/版式的模板，交付**可打开、可继续编辑、证据可追溯、渲染可复核**的演示文稿。本版核心突破是**输出契约完整**：把 `result.json` 当作一份有 schema 的文档，字段逐一对齐题目的 `output_contract`，每次写入都记字段级 `change_log`。

**何时使用**：任务输入是 `/input/case.json` + `/input/task.md`，且要求产出 PPTX、证据映射与渲染记录时启用。每个案例从实际输入文件现做，不预制答案、不夹带白板。

**核心判据**（决定成败，不看页数）：

1. 模板是否被真实套用（母版/版式/占位符继承关系可在 pptx XML 查到）；
2. 页内文字、数字、图号与源材料一致，每条结论可指回材料的 locator + 逐字 quote；
3. `result.json` 是否与 `output_contract` 逐字段对齐，他人能否按 `change_log` 复跑核对。

## 2. 本版设计取舍（与参考方案的区别）

参考方案把重心放在证据溯源 schema v2。本版在保持证据溯源的前提下，把**契约完整性**提到第一优先级，形成可辨识取舍：

- **契约优先**：先解析 `output_contract`，再落盘。init 阶段即写入全部契约字段（未知键保留、缺失值显式 `null`/`[]`），绝不中途增删键。
- **字段级变更审计**：`change_log` 每条 `{at, phase, field_path, old, new, note}`，`field_path` 指向 `presentation.pptx_path` 这样的叶子，形成可复算的 diff。
- **契约一致性自检**：`validate`/`finalize` 用 schema 逐字段校验，缺字段/类型错记入 `errors`，退出码区分成功 / 部分完成 / 契约违规。

## 3. 输入契约

- 原始输入在 `/input/case.json`（含 `case_id`、材料路径、约束与可能的 `output_contract`）与 `/input/task.md`。
- 论文/模板/图表按题面路径给出；PDF 为原文件，无预提取答案层。**读真实文件**，不按标签脑补内容。
- 工作区 `/app/work/`（提取文本、中间 JSON、页计划），最终产物写 `/app/output/`。
- 可用工具见 `environment/resources.yaml`（pdf-text-tool、pdf-render-tool、ocr-tool、office-renderer、font-discovery、scientific-python 等）；本 Skill 的三个脚本只用 Python 标准库。
- 单文件读取上限 2MB，超限跳过并记入 `degradations`。

## 4. 输出契约

必须产出 `/app/output/result.json`。字段优先级：`case.json` 自带 `output_contract` 时以其为权威 schema，**原样回填全部键**（缺值给 `null`/`[]`，不改名、不删键）；否则用规范契约并补齐 `status / sources / uncertainty / pending_human / errors / degradations / runtime / change_log`。

```json
{
  "case_id": "…",
  "status": "ok|partial|insufficient_evidence|input_error|failed",
  "presentation": {"pptx_path": null, "pdf_path": null, "png_paths": [],
                    "slide_count": null, "page_plan": []},
  "evidence_map": {"schema": "evidence-map/v2", "pages": []},
  "render_record": {"source_files": [], "template_file": null, "layouts_used": [],
                    "fonts": [], "exports": [], "integrity": null,
                    "media": [], "checks": []},
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [],
  "runtime": {"started_at": null, "finished_at": null,
               "phase_order": [], "phase_timings": {}},
  "change_log": []
}
```

- `presentation`：可编辑演示文件；`page_plan[]` 每页 `{index,title,claim,layout,notes,refs}`。
- `evidence_map`：页级证据映射，每页 `{page_index,page_title,claims[]}`，claim 含 `{claim_id,claim,type,status,evidence[]}`，evidence 含 `{locator,quote,verbatim,confidence}`。
- `render_record`：源文件、模板、版式、字体、导出件、完整性、逐页检查记录。
- 可编辑产物**必须**同时给真实渲染的 PDF/PNG 预览（魔数检查通过）。字段详义见 `references/output_contract.md`。

## 5. 执行流程（总预算 900 秒 / 64 次模型请求 / 单响应 ≤16384 token）

**硬规则：前 3 分钟内必须跑 `--phase init` 落盘一版完整结果骨架**，之后只做增量改进；任何一步失败都保留已落盘的部分结果。

| 阶段 | 时间 | 动作（输入 → 输出） |
|---|---|---|
| 0 引导 | 0–3 min | 读 `/input/case.json`+`task.md`，清点文件；`python3 -B scripts/main.py --phase init --input /input --output /app/output --work /app/work` → 写完整 `result.json` 骨架 + `work/input_inventory.json` |
| 1 提取 | 3–8 min | pdf-text-tool/pdftotext 提取论文到 `work/extracted/*.txt`；OCR 处理扫描页；font-discovery 查字体 |
| 2 页计划 | 5–10 min | 提炼研究问题/方法/结果/限制，设计页级主张、图引用、讲解顺序与版式 → `work/page_plan.json` |
| 3 证据映射 | 8–11 min | `--phase evidence` → 从页计划生成 locator+逐字 quote 的证据映射并入 result |
| 4 制作 | 11–13 min | office-renderer 真实套用模板：选对 layout/占位符，写正文+备注，图表等比缩放，统一字号间距阶梯 → `/app/output/*.pptx`，导出 PDF/PNG |
| 5 校验收口 | 13–15 min | `--phase validate --pptx <f> --pdf <f> --png <f…>` 再 `--phase finalize` → 修溢出/字体/图号，最多 2 轮，写 `result.json` |

请求预算纪律：文本只提取一次并缓存到 `/app/work`，每步 1–2 次请求，留余量给返工。

## 6. 自检清单（逐条勾选，对应评分维度）

- [ ] 提交前跑 `python3 -B scripts/selftest.py`：空输入/坏 JSON/合成案例/幂等/契约一致性五类自动验证，退出码 0（5/5）表示通过。
- [ ] `result.json` 含 `case_id` 与 `output_contract` 全部字段，缺值显式 `null`/`[]`，未知键未丢。
- [ ] 逐页完成后按 `references/checklist.md` 勾选；未满足项写 `uncertainty`，证据缺口写 `pending_human`，不假装通过。
- [ ] 每次字段变更写 `change_log`（含 `field_path`/`old`/`new`），终态可复算。
- [ ] 可编辑 pptx + 真实 PDF/PNG 预览齐备，魔数检查通过；母版/版式继承关系在 `render_record.integrity` 可查。
- [ ] 确定性检查（结构/魔数/定位/契约）交脚本；视觉套用、数值语义、逐页渲染一致只能人工核，边界在 checklist 标明。

## 7. 降级策略（诚实 > 完整）

- **缺输入文件/缺模板版式/缺字体/图表源失效/导出失败**：逐条写 `uncertainty`（`{code,page?,detail}`），`status` 降为 `partial` 或 `failed`，`change_log` 记原因与时间戳。
- 模板缺所需 layout：用最接近的 layout 显式命名并记入 `render_record.layouts_used` 的替代关系，不谎称“已继承”。
- 字体缺失：font-discovery 查可用字体，回退字体记入 `render_record.fonts`，禁止假装字体存在。
- 证据未定位：结论写 `pending_human`，`quote` 留空，不编造逐字片段；多来源数值冲突标 `source_conflict` 并保留两个来源。
- 图源失效/导出件无法生成：如实保留 `null` 路径并说明，**不伪造文件、不编造分数或软件状态**。
- 部分结果也要完整落盘：init 就写好所有契约字段，后续只填充，契约完整性不因降级而破坏。

## 8. 脚本与资源

- `scripts/main.py`：分阶段编排（init/evidence/validate/finalize），契约优先、幂等合并、异常尽力落盘；`--help` 查看参数。退出码：0=成功，1=部分/失败但已落盘，2=参数错误。
- `scripts/core_impl.py`：共享实现——稳健 IO、输入发现、契约 schema 解析与校验、字段级 change_log、pptx/PDF/PNG 结构检查。
- `scripts/selftest.py`：自检（空输入/坏 JSON/合成案例/幂等/契约一致性），纯临时目录运行，不产生正式测试产物。
- `references/output_contract.md`：result.json 全字段说明与契约校验规则；`references/checklist.md`：自检清单（自动/人工边界）。

## 9. 边界

- 不做“通用大而全”：一个 Skill 只解决“论文+模板→pptx+PDF+证据映射”一类任务。
- 没有真实材料时输出 `insufficient_evidence` 并列缺口，不用示例填充；不夹带预写答案、不预置正式测试产物。
- 契约字段的“存在性、类型、完整性”由脚本自动保证；“内容的学术正确性、渲染的视觉质量”属人工/模型判断，不在脚本边界内。
