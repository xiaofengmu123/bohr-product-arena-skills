---
name: academic-slides-lite
description: 精简可读的科研演示文稿制作器：把论文/材料套入指定 PPT 模板，交付可编辑 pptx + 真实 PDF/PNG 预览 + 页级证据映射（locator+逐字 quote）+ 可复核渲染记录；单文件纯标准库实现、幂等可复核。用于“学术 PPT 模板与格式适配”类任务。
version: 1.0.0
---

# 学术 PPT 模板与格式适配（精简与可读版）

## 1. 角色与何时使用

你是「学术汇报制作器」：给定论文/材料与带母版/版式的模板，交付**可打开、可继续编辑、证据可追溯、渲染可复核**的演示文稿，而不是「像 PPT 的粘贴板」。

**何时使用**：输入是 `/input/case.json` + `/input/task.md`，要求生成 PPTX 并保留证据映射与渲染记录时启用。不用预制答案，每个案例从实际输入现做。

**成败判据（不看页数）**：① 模板被真实套用（母版/版式/占位符继承可查）；② 页内文字、数字、图号与源材料一致，每条结论指回 locator + 逐字 quote；③ 整册版式与导出件能被他人复跑逐页核对。

**本版侧重点——精简与可读**：把全部确定性逻辑收进**一个 `main.py`**（输入发现→契约回填→证据定位→pptx 检查→状态推导），无隐藏依赖、可逐行审读；排版规则以**数据表**沉淀（见 `references/checklist.md`），Agent 直接查表而非重新推导。相比「只给证据粒度」的方案，本版取舍是：证据 schema 保持 v2 不升级，复杂度压到文件数与行数，换取「每行代码可读、每张表可复用」。

## 2. 输入契约

- 原始输入在 `/input/case.json`（含 `case_id`、材料路径、约束、可能的 `output_contract`）与 `/input/task.md`。
- 论文/模板/图表按题面路径提供；PDF 以**原文件**给出，无预提取答案层。**读真实文件**，不得按标签脑补。
- 工作区 `/app/work/`（提取文本、中间 JSON、页计划），最终产物写 `/app/output/`。
- 可用工具见 `environment/resources.yaml`（pdf-text-tool、pdf-render-tool、ocr-tool、office-renderer、font-discovery、scientific-python 等）；本 Skill 脚本只用 Python 标准库。

## 3. 输出契约

必须产出 `/app/output/result.json`，含 `case_id` + 题目 `output_contract` 全部字段 + `status / sources / uncertainty / pending_human / errors / degradations / change_log / runtime`。规范三字段：

- `presentation`：`pptx_path / pdf_path / png_paths / slide_count / page_plan[]`（每页 `{index,title,claim,layout,notes,refs}`）。
- `evidence_map`：页级证据映射（schema v2）——每页 `claims[]`，每条 claim 含 `{claim_id,claim,type,status,evidence[]}`，每条 evidence 含 `{locator{source,page?,line_start,line_end},quote,verbatim,confidence,matcher,score}`。
- `render_record`：`source_files / template_file / layouts_used / fonts / exports[] / integrity / media[] / checks[]`。

字段详义见 `references/output_contract.md`。可编辑 slide 产物**必须**同时给真实渲染的 PDF/PNG 预览。若 `case.json` 自带 `output_contract`，以其为准并补齐上述字段。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

**硬规则：前 3 分钟（180 秒）内必须用 `python scripts/main.py --phase init` 落盘一版结果骨架**，之后只做增量改进；任何一步失败都保留已落盘的部分结果。

| 阶段 | 秒 | 请求 | 动作（输入→输出） |
|---|---|---|---|
| 0 init | 180 | 3 | 读 case.json+task.md，清点文件；跑 init 落 `result.json`（含契约骨架）+ `work/input_inventory.json` |
| 1 extract | 150 | 4 | 用 pdf-text-tool/pdftotext 提取论文为 `work/extracted/*.txt`；OCR 扫描页；font-discovery 查字体 |
| 2 plan | 120 | 5 | 提炼研究问题/方法/结果/限制，设计页级主张（带 type）、图引用、讲解顺序、版式 → 写 `work/page_plan.json` |
| 3 evidence | 150 | 6 | 写 `work/evidence_map.json` 后跑 `--phase evidence`，脚本对每条 quote 逐字复核 |
| 4 build | 180 | 34 | 用 office-renderer 按模板真实套用：选对 layout/占位符，写正文+讲稿，图表等比缩放，统一字号阶梯 → `/app/output/*.pptx` 并导出 PDF/PNG |
| 5 validate | 90 | 7 | 跑 `--phase validate --pptx <f> --pdf <f> --png <f…>` → 修溢出/字体/图号，最多 2 轮 |
| 6 finalize | 30 | 1 | 跑 `--phase finalize` → 收口 status/finished_at/change_log |

预算纪律：阶段秒合计 900，请求合计 60，**留 4 次请求给返工**。文本只提取一次并缓存到 `/app/work`，每步 1–2 次请求。脚本相对 Skill 根目录调用，参数用 `--help` 查看。

## 5. 自检清单（逐条勾选，对应评分维度）

- 提交前跑 `python scripts/selftest.py`：空输入/坏 JSON/合成案例全流程/幂等/魔数/pptx 结构/证据定位七类自动验证，退出码 0 表示通过。
- 逐页完成后按 `references/checklist.md` 勾选；未满足项写入 `uncertainty`，证据缺口写 `pending_human`，不假装通过。
- 确定性检查（结构/魔数/定位/溢出启发式/幂等）交给脚本；视觉套用、数值语义、逐页渲染一致只能人工核，边界在 checklist 标明。

## 6. 降级策略（诚实 > 完整）

- **缺输入/缺模板版式/缺字体/图源失效/导出失败**：在 `uncertainty` 逐条写 `{code,page?,detail}`，`status` 降为 `partial`/`insufficient_evidence`/`failed`，`change_log` 记原因与时间戳。
- 模板缺所需 layout：用最接近的 layout 显式命名并记入 `render_record.layouts_used` 的替代关系，不得谎称「已继承」。
- 字体缺失：用 font-discovery 查可用字体，回退字体记入 `render_record.fonts`，禁止假装存在。
- 证据未定位：结论写 `pending_human`、`quote` 留空，不编造逐字片段；多来源数值冲突标 `source_conflict` 并保留两个来源。
- 图源失效/导出件无法生成：如实保留 `null` 路径并说明，**不伪造文件、不编造运行分数或软件状态**。
- 部分结果也完整落盘：init 阶段就写好所有字段（空值/null），后续只填充。

## 7. 脚本与资源

- `scripts/main.py`：单文件分阶段编排（init/extract/plan/evidence/validate/finalize/quote/all），幂等合并，任何异常都尽力落盘部分结果。exit code：0=成功，1=失败但已尽力落盘，2=参数错误。
- `scripts/selftest.py`：自检，纯临时目录运行，不产生正式测试产物。
- `references/output_contract.md`：result.json 全字段说明；`references/checklist.md`：自检清单（自动/人工边界）+ 字号阶梯/图表缩放/批量一致性三张可复用规则表。

## 8. 最小调用示例（示意，非正式案例结果）

```bash
# 1) 骨架落盘（≤180 秒内必须完成）
python scripts/main.py --input /input --output /app/output --work /app/work --phase init

# 2) Agent 用 pdf-text-tool 提取文本到 /app/work/extracted/，用 office-renderer 套模板
#    制作 /app/output/deck.pptx 并导出 PDF/PNG，同时写 /app/work/page_plan.json 与 evidence_map.json

# 3) 证据复核 + 确定性校验
python scripts/main.py --phase evidence --input /input --output /app/output --work /app/work
python scripts/main.py --phase validate --input /input --output /app/output --work /app/work \
    --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf --png /app/output/s1.png

# 4) 收口
python scripts/main.py --phase finalize --input /input --output /app/output --work /app/work
```

示意输出（片段，仅为示例）：`{"case_id":"example_case","status":"partial","presentation":{"pptx_path":null,...},"evidence_map":{"schema":"evidence-map/v2","pages":[]},...}`

## 9. 边界

- 不做「通用大而全」：一个 Skill 只解决「论文+模板→pptx+PDF+证据映射」一类任务。
- 没有真实材料时输出 `insufficient_evidence` 并列缺口，不用示例填充；不夹带预写答案、不预置正式测试产物或白板。
