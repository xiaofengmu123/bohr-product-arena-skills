# result.json 与中间表示（IR）字段说明

`/app/output/result.json` 是每个案例的最终结构化产物。若 `case.json` 自带
`output_contract`，先原样回填其全部键（缺值给 `null`/`[]`，不改名、不删未知键），
再补齐本文件所述字段。

## 1. 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 输入标识，优先取 case.json 的 `case_id/id/armiId`，否则扫 task.md 的 `challenge_id` |
| `status` | string | `ok \| partial \| insufficient_evidence \| input_error \| failed`，由 errors/degradations/uncertainty 诚实推断 |
| `presentation` | object | 可编辑演示文件与页计划（见 §2） |
| `evidence_map` | object | 页级证据映射（见 §3） |
| `render_record` | object | 渲染与版本记录（见 §4） |
| `intermediate` | object | 中间表示落盘指针（见 §5），本版核心 |
| `sources` | array | 输入材料清单（rel/path/kind/size_bytes） |
| `uncertainty` | array | 逐条 `{code,page?,detail}`，未确认/降级项 |
| `pending_human` | array | 证据缺口或需人工确认项 |
| `errors` | array | 运行错误（坏 JSON、阶段失败等） |
| `degradations` | array | 降级处理记录（缺工具、缺字体等） |
| `change_log` | array | 按时间戳的阶段动作记录，供复跑核对 |
| `runtime` | object | `started_at / finished_at / phase_order[]` |

## 2. presentation

- `pptx_path`：可编辑 pptx 绝对路径；无法生成时给 `null` 并记 uncertainty。
- `pdf_path`：真实渲染 PDF 路径；`png_paths`：逐页 PNG 预览路径列表。
- `slide_count`：页数（与 pptx 实际页数一致）。
- `page_plan[]`：每页 `{index,title,claim,claim_type,layout,figure_refs[],notes,refs[]}`。
  `claim_type` 建议取 `research_question/method/result/limitation/conclusion`；
  `refs[]` 为 `{source,page?,quote}` 的轻量定位（完整定位见 evidence_map）。

## 3. evidence_map（schema evidence-map/v2）

- `pages[]`：每页 `{page_index,page_title,claims[]}`。
- `claims[]`：每条 `{claim_id,claim,type,status,evidence[]}`；
  `status` ∈ `grounded \| pending_human \| source_conflict \| not_reported`。
- `evidence[]`：每条 `{locator{source,page?,line_start,line_end},quote,verbatim,
  confidence,matcher,score}`。`quote` 必须是材料原文的逐字片段；未定位到则
  `quote` 留空、`status` 写 `pending_human`，绝不编造。

## 4. render_record

- `source_files`：源文件清单；`template_file`：所用模板路径。
- `layouts_used[]`：实际使用的版式，缺版式时的替代关系在此显式记录。
- `fonts[]`：使用/回退字体（缺字体时记录回退关系，禁止假装存在）。
- `exports[]`：`{file,kind,at}` 导出件清单；`integrity`：`{pptx,pdf,pngs,checks[]}`，
  其中 pptx 含 `slide_layout_map/masters/layouts/theme/errors`；`media[]`：图元来源与容器。
- `checks[]`：自动检查结果（魔数、结构、溢出启发式）。

## 5. intermediate（本版突破方向）

四类 IR 文件落盘在 `/app/work/`，`intermediate` 记录其相对路径（相对 `/app/output`）
与 schema 版本。IR 链为 `输入清点 → 文本索引 → 页计划 → 图/版式模型 → 页规格 →
pptx → 渲染记录`，可逐级单独复核、单独重放。

| IR 文件 | schema | 内容 |
|---|---|---|
| `input_inventory.json` | ir/input-inventory/v1 | `case_json/task_md/materials[]/templates[]`，输入清点 |
| `extract_index.json` | ir/extract-index/v1 | 每份材料的提取文本路径、页数、字符数、locator 索引 |
| `plan.json` | ir/plan/v1 | `deck_title/audience/slide_budget/pages[]`，页级主张与讲解顺序 |
| `figure_model.json` | ir/figure-model/v1 | 每图 `{id,source,aspect,container,caption,refs[]}`，图元与容器、缩放模型 |
| `layout_model.json` | ir/layout-model/v1 | `template_file/masters[]/layouts[]/theme_fonts/theme_colors`，模板版式模型 |
| `evidence_map.json` | evidence-map/v2 | 与 §3 同构，Agent 先写 IR 再并入 result |
| `page_specs.json` | ir/page-specs/v1 | 每页 `{index,layout,title_spec,body_specs[],figure_specs[],font_ladder,checks[]}`，页级内容规格 |

重放原则：给定 `plan + figure_model + layout_model + evidence_map + page_specs`，
可复现“写哪些页、套哪个版式、放哪些图、字号间距怎么定”，并据
`render_record.integrity` 逐页核对母版/版式/占位符继承与导出魔数。
