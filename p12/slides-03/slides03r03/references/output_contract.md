# result.json 输出契约（确定性版）

本文件定义 `/app/output/result.json` 的完整字段；`case.json` 若自带
`output_contract`，以其键为准并补齐下列字段，未知键原样保留（缺值填 `null`/`[]`）。

## 0. 确定性约定（本版核心）

- canonical `result.json` 由脚本以 `sort_keys=True + ensure_ascii=False + indent=2`
  序列化，**不含墙钟**（wall-clock 写独立文件 `/app/work/run_record.json`）。
- 同一输入两次运行，`result.json` 字节一致；`finalize` 阶段写入
  `determinism.content_sha` 作为内容密封，`validate` 阶段复核。
- 所有枚举、文件发现、列表合并均为稳定排序；无随机、无依赖运行顺序的字段。

## 1. 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 来自 case.json 的 `case_id`/`id`/`armiId`，否则取 task.md 的 `challenge_id`，再退 `unknown_case` |
| `status` | string | `ok` / `partial` / `insufficient_evidence` / `input_error` / `in_progress`；必须诚实 |
| `sources` | list | 输入来源：case.json、task.md 与全部 materials，每项 `{rel,path,kind,size_bytes?,sha256?}` |
| `presentation` | object | 见 §2 |
| `evidence_map` | object | 见 §3 |
| `render_record` | object | 见 §4 |
| `determinism` | object | `{schema:"determinism/v1",content_sha,verified}`；对除本字段外的全部内容哈希 |
| `runtime` | object | `{phase_order[],request_budget,time_budget_seconds}`；不含墙钟 |
| `uncertainty` | list | 未满足项/无法判断项 `{code,page?,detail}` |
| `pending_human` | list | 需人工确认项（证据未定位、视觉核对）`{claim_id?,quote?,detail}` |
| `errors` / `degradations` | list | 运行时错误与降级记录 |
| `change_log` | list | 确定性修改记录 `{step,phase,detail,status?}`；不记墙钟 |

`status` 取值规则：材料不足 → `insufficient_evidence`；输入坏 JSON → 记入
`errors` 并继续；任一步失败但已落盘部分结果 → `partial`。

## 2. presentation

| 字段 | 类型 | 说明 |
|---|---|---|
| `pptx_path` | string/null | 可编辑演示文件绝对路径；无法生成则 `null` 并记 uncertainty |
| `pdf_path` | string/null | 真实渲染的 PDF 预览 |
| `png_paths` | list | 真实渲染的 PNG 预览（逐页） |
| `slide_count` | int/null | 页数 |
| `page_plan` | list | 每页 `{index,title,claim,type,layout,notes,refs[],figures[]}` |

可编辑 Office/slide 产物必须同时给真实渲染的 PDF/PNG 预览；缺失在
`render_record.exports` 与 `uncertainty` 中说明。

## 3. evidence_map（schema `evidence-map/v2`）

- 顶层 `{schema, pages[], stats?}`；`pages[]` 每项 `{page_index,page_title,claims[]}`。
- 每个 claim：`{claim_id,claim,type,status,evidence[]}`；`type` ∈
  `research_question|method|result|limitation|conclusion|figure_ref`；`status` ∈
  `supported|partial|pending_human|source_conflict`。
- 每条 evidence：`{locator,quote,verbatim,confidence,matcher,score}`。
  - `locator`：`{source,page?,line_start,line_end,char_start,char_end}`；来源为
    论文/材料路径或 `work/extracted/*.txt`。
  - `quote`：材料逐字原文；未定位则 `pending_human`、`verbatim=false`、`quote` 保留但标注。
  - `matcher`：`exact|exact_ci|normalized|normalized_ci|fuzzy|none`；`confidence`
    依次 `1.0/0.95/0.8/0.7/0.5/0.0`，由 `scripts/core_impl.py` 确定性计算。
  - 数值冲突：同一指标两个来源不一致 → 两者都记录并标 `status=source_conflict`。

## 4. render_record

| 字段 | 类型 | 说明 |
|---|---|---|
| `source_files` | list | 源材料清单（含 sha256） |
| `template_file` | string/null | 实际套用的模板 |
| `layouts_used` | list | 每页用的版式；缺失版式时记替代关系 |
| `fonts` | list | 使用/回退字体；缺失如实记录 |
| `exports` | list | 导出件与状态 |
| `integrity` | object | pptx OPC 完整性：`slide_count/slide_layout_map/layout_master_map/integrity_ok/errors` |
| `overflow_scan` | list | 文本框溢出启发式结果（仅提示，需人工确认） |
| `media` | list | 插入图表清单 |
| `checks` | list | 自动检查结果：`magic/pptx_integrity/determinism/contract` |

## 5. 伴随文件（非 result.json）

- `/app/work/build_manifest.json`：输入内容哈希清单（`{schema,files[]}`），用于输入变化检测与复现。
- `/app/work/run_record.json`：墙钟时间、python 版本、平台、`content_sha`；允许每次不同。
- `/app/work/input_inventory.json`：完整输入清单（含 materials 的 sha256）。
- `/app/work/extracted/*.txt`：论文/材料提取文本（只提取一次并缓存）。
- `/app/work/page_plan.json`、`/app/work/evidence_draft.json`：页计划与证据草稿（Agent 写）。
