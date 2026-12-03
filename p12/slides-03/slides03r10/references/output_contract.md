# result.json 输出契约与 fit_report 字段说明

`/app/output/result.json` 是每个案例的最终结构化产物。若 `case.json` 自带
`output_contract`，先**原样回填其全部键**（缺值给 `null`/`[]`，不改名、不删未知键），
再补齐本文件所述字段。`scripts/main.py --phase init` 负责落盘完整骨架，
后续阶段只做增量填充。

## 1. 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 输入标识，优先取 case.json 的 `case_id/id/armiId`，否则扫 task.md 的 `challenge_id` |
| `status` | string | `ok \| partial \| insufficient_evidence \| input_error \| failed`，由 errors/degradations/uncertainty 诚实推导（见 §6） |
| `presentation` | object | 可编辑演示文件与页计划（见 §2） |
| `evidence_map` | object | 页级证据映射（见 §3） |
| `render_record` | object | 渲染与版本记录（见 §4） |
| `fit_report` | object | 版式约束求解结果（见 §5），本版突破方向 |
| `sources` | array | 输入材料清单（rel/path/kind/size_bytes） |
| `uncertainty` | array | 逐条 `{code,page?,detail}`，未确认/降级项 |
| `pending_human` | array | 证据缺口或需人工确认项 |
| `errors` | array | 运行错误（坏 JSON、阶段失败等，fatal 项为 `{code,severity:"fatal",detail}`） |
| `degradations` | array | 降级处理记录（缺工具、缺字体、缺材料等） |
| `change_log` | array | 按时间戳的阶段动作记录 `{at,phase,detail,status?}`，供复跑核对 |
| `runtime` | object | `started_at / finished_at / budget_seconds / budget_requests / phase_order[]` |

## 2. presentation

- `pptx_path`：可编辑 pptx 绝对路径；无法生成时给 `null` 并记 uncertainty。
- `pdf_path`：真实渲染 PDF 路径；`png_paths`：逐页 PNG 预览路径列表。
- `slide_count`：页数（与 pptx 实际页数一致，由 `inspect_pptx` 回填）。
- `page_plan[]`：每页 `{index,title,claim,claim_type,layout,figure_refs[],notes,refs[]}`。
  `claim_type` 建议取 `research_question/method/result/limitation/conclusion`；
  `refs[]` 为 `{source,page?,quote}` 轻量定位（完整定位见 evidence_map）。

## 3. evidence_map（schema evidence-map/v2）

- `pages[]`：每页 `{page_index,page_title,claims[]}`。
- `claims[]`：每条 `{claim_id,claim,type,status,evidence[]}`；
  `status` ∈ `grounded | pending_human | source_conflict | not_reported`。
- `evidence[]`：每条 `{locator{source,page?,line_start,line_end,char_start,char_end},
  quote,verbatim,confidence,matcher,score}`。
  `quote` 必须是材料原文的逐字片段，`matcher` ∈ `exact | normalized | fuzzy_prefix | not_found`；
  未定位到则 `quote` 留空、`status` 写 `pending_human`，绝不编造。
  多来源数值冲突时两个来源都记录并标 `source_conflict`。

## 4. render_record

- `source_files`：源文件清单；`template_file`：所用模板路径。
- `layouts_used[]`：实际使用的版式，缺版式时的替代关系在此显式记录。
- `fonts[]`：使用/回退字体（缺字体时记录回退关系，禁止假装存在）。
- `exports[]`：`{file,kind,at}` 导出件清单。
- `integrity`：`{pptx,pdf,pngs}`。其中 `pptx` 含 `slide_count / slide_layout_map /
  masters / layouts / theme_fonts / errors`，`slide_layout_map` 每项含
  `slide_index / slide_part / layout_part / master_part / inherits_layout /
  inherits_master / slide_text`，直接证明母版/版式/占位符继承真实发生。
- `media[]`：图元来源与容器；`checks[]`：自动检查结果（魔数、结构、溢出启发式）。

## 5. fit_report（schema layout-fit/v1，本版核心）

本 Skill 以「版式约束求解与预演校验（fit-then-write）」为突破方向：正文在写进
pptx 之前，先用确定性字符宽表估算行数、行高，判断是否溢出容器，再选字号；
图表按容器等比缩放（contain 留白 / cover 裁切）。求解结果落盘为：

- `pages[]`：每页 `{page_index,page_title,boxes[],figures[]}`。
  - `boxes[]`：`{role,box_id,box_w_in,box_h_in,chars,chosen_pt,fits,below_min,suggestion}`。
  - `figures[]`：`{figure_id,mode,out_w,out_h,scale,valid,centered,note}`。
- `summary`：`{boxes_total,boxes_fit,boxes_below_min,figures_total,figures_valid}`。
- `path`：`work/fit_report.json` 相对 `/app/output` 的路径。

**硬规则**：`below_min=true` 时不得靠压字号硬塞，必须拆页或缩短结论；该规则由
`main.py --phase fit` 确定性执行，并把溢出框写入 `uncertainty`（code=`box_overflow`）。
字号阶梯默认值见 `references/checklist.md`，逐 box 可覆盖。

## 6. status 推导（诚实 > 完整）

`derive_status` 按最差情形单调升级，防止把失败冲淡：

1. 存在 `severity:"fatal"` 的 errors → `failed`；
2. 输入缺失 / 坏 case.json → `input_error`；
3. 存在 `no_material` 降级，或证据全部未定位（`pending_human` 非空且未定位数≥条数）→ `insufficient_evidence`；
4. 其余 errors/degradations/uncertainty → `partial`；
5. 无上述项 → `ok`。

退出码语义：0=成功；1=失败但已尽力落盘部分结果；2 保留（参数错误）。
