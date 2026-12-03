# result.json 输出契约说明（academic-slides-contract）

本文说明 `result.json` 的字段语义、契约解析规则与一致性校验规则。脚本侧实现见
`scripts/core_impl.py` 的 `build_skeleton` / `validate_contract`。

## 1. 契约来源与优先级

1. 若 `/input/case.json` 含 `output_contract`（object），以其为权威 schema：
   全部键原样保留，缺值给 `null`/`[]`，**不改名、不删未知键**。
2. 规范契约（canonical）字段始终补齐：`case_id`、`status`、`presentation`、
   `evidence_map`、`render_record`、`sources`、`uncertainty`、`pending_human`、
   `errors`、`degradations`、`runtime`、`change_log`。
3. 两者同名嵌套 object 时合并子键（题目键优先、规范键补齐）；标量/列表键
   以规范默认值填充，不覆盖题目已有值。

## 2. 顶层字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `case_id` | string | 是 | 取自 case.json 的 `case_id`/`id`/`armiId`，或 task.md 的 `challenge_id` |
| `status` | string | 是 | `ok` / `partial` / `insufficient_evidence` / `input_error` / `failed` / `in_progress` |
| `presentation` | object | 是 | 可编辑演示文件与页计划 |
| `evidence_map` | object | 是 | 页级证据映射 |
| `render_record` | object | 是 | 渲染与版本记录 |
| `sources` | array | 是 | 输入来源清单（case.json、task.md、材料） |
| `uncertainty` | array | 是 | 未满足项/不确定项 |
| `pending_human` | array | 是 | 需人工核对的证据缺口 |
| `errors` | array | 是 | 结构/契约/运行错误 |
| `degradations` | array | 是 | 降级处置记录 |
| `runtime` | object | 是 | 运行痕迹（起止时间、阶段顺序、阶段时间戳） |
| `change_log` | array | 是 | 字段级变更记录 |

## 3. presentation

- `pptx_path` / `pdf_path`：主产物与预览路径，文件必须真实存在；未生成时保留 `null`。
- `png_paths`：逐页渲染预览路径数组；可编辑产物必须同时给真实 PDF/PNG 预览。
- `slide_count`：由 `validate` 阶段从 pptx 结构回填（`ppt/slides/slideN.xml` 计数）。
- `page_plan[]`：每页 `{index, title, claim, layout, notes, refs}`，`layout` 为实际使用的
  模板版式名，`refs` 为来源定位（如 `paper.pdf#p3`）。

## 4. evidence_map

- `schema`：固定 `"evidence-map/v2"`。
- `pages[]`：每页 `{page_index, page_title, claims[]}`。
- 每条 claim：`{claim_id, claim, type, status, evidence[]}`；`type` 取
  `problem/method/result/limit/…`，`status` 取 `ok`/`pending_human`/`source_conflict`。
- 每条 evidence：`{locator, quote, verbatim, confidence}`。
  - `locator`：材料内定位（`materials/paper.pdf#p3` 或 `行号范围`）。
  - `quote`：只取材料原文逐字片段；未定位到则留空，`pending_human` 显式声明，**不编造**。
  - `verbatim`：`quote` 非空时必须为 `true`，否则记 `non_verbatim_quote` 错误。
  - `confidence`：`high/medium/low`。

## 5. render_record

- `source_files`：源论文/图表文件清单。
- `template_file`：指定模板路径。
- `layouts_used`：每页实际版式；版式替代关系须在此显式命名，不谎称“已继承”。
- `fonts`：使用字体与回退字体；缺字体时记录回退，禁止假装字体存在。
- `exports`：导出件清单（pptx/pdf/png）。
- `integrity`：pptx 结构检查结果，含 `valid`、`slide_count`、`slide_layout_map`
  （第 N 页 → 所用 slideLayout 的 Target，证明母版/版式继承关系可查）、
  `has_master`、`notes_slide_count`。
- `media`：内嵌图表/图片记录。
- `checks[]`：逐项产物检查（pptx 结构、pdf/png 魔数）。

## 6. change_log（字段级）

每条 `{at, phase, field_path, old, new, note}`：

- `field_path` 指向叶子字段（如 `presentation.pptx_path`、`evidence_map.pages`）。
- 相同 `phase + field_path + new` 幂等去重，重复运行不重复记账。
- 终态 `result.json` 可由此 diff 复算，支撑他人独立复核。

## 7. 一致性校验规则（`validate_contract`）

- 契约键缺失 → `missing_field`；`case_id` 为空 → `empty_case_id`；
  `status` 不在允许集合 → `bad_status`；对象/数组类型不符 → `bad_type`。
- 校验问题写入 `errors`（code=`contract_violation`），不阻断落盘；
  `finalize` 据此把 `status` 判为 `partial`。
- 脚本只保证“字段存在、类型、完整性”的确定性；内容学术正确性与视觉渲染质量
  属人工/模型判断，不在自动边界内。
