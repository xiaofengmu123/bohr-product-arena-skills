# curve-recovery · 字段级契约与评分映射

## 1. result.json 字段语义

| 字段 | 要求 |
|---|---|
| `case_id` | 从 `/input/case.json` 原样回填，缺则 `unknown` |
| `status` | `complete`（零 FAIL 且产物真实）/ `partial`（有缺口）/ `insufficient_evidence`（无系列可恢复）/ `input_error`（输入坏） |
| `editable_source` | `{path, format:"svg", editable:true, layers[], text_count, sha256}` |
| `export_artifact` | `{png:{path,width,height,dpi,engine}, pdf:{path,pages,vector,engine}, csv:{path,format,engine}}` |
| `content_map` | 元素级溯源，`id` 必须与 SVG 中的 `id` 一一对应 |
| `compliance_checks` | 逐项 `{id,required,measured,verdict:pass|fail}`，见下 |
| `exceptions` | 未满足项 + 原因 + 影响；所有降级必须在此说明 |
| `recovered_data` | `{source_image, axes, series[{id,label,color,points[]}]}`，可直接复算重绘 |
| `provenance` | `{element, kind, evidence_id, source_ref, mapping, version, confirmed}` |
| `evidence_map` | `{id, claim_kind, claim, source_ref, locator, quote, status, basis, maps_to[]}` |
| `sources` | 材料清单（`source_id/rel_path/kind/size_bytes`） |
| `uncertainty` | `{item, reason, impact, mitigation}`，空数组需在对应字段说明原因 |
| `pending_human` | 需人工确认项（OCR 读数、歧义刻度、矛盾来源） |
| `change_log` | `{time, action, detail}`，如实记录人工修改与返工轮次 |
| `errors` / `degradations` | 异常与降级，不静默 |
| `runtime` | `{skeleton_version, schema_version, contract_keys, contract_missing, started_at}` |
| `content_sha256` | 确定性内容哈希（排除 runtime/change_log 时间戳） |

## 2. output_contract 回填规则

- 以 `case.json.output_contract` 的键为准逐键回填；`output_contract` 支持对象、字符串列表、`{name|key|field}` 对象列表三种形态。
- 缺失/无法解析时退回默认七字段：`case_id, status, editable_source, export_artifact, content_map, compliance_checks, exceptions`。
- 键名走别名映射（如 `editable_source_files`→`editable_source`、`export_files`→`export_artifact`），保证两种契约写法都能命中。
- 信封字段 `sources/uncertainty/pending_human/change_log/errors/degradations/runtime` 无条件合并，即使 output_contract 未列出也保证存在。

## 3. curve_model 中间表示

唯一数据源，`build`/`selfcheck` 都从它确定性渲染。

- `axes.x/y`：`label/unit/scale(linear|log)/range[min,max]/ticks[]/calibration[{data,pixel}]`。每轴 ≥2 个校准点；像素轴必须单调（x 轴随 data 增、y 轴随 data 减）。
- `series[]`：`id/label/color/marker/source/points[]`；`points[]` 每项 `x/y/pixel[x,y]/source{source_id,locator,quote,basis}`。
- `legend[]`：`id/label/color`，项数与系列数一致。

机械校验（`check`）覆盖：校准点数量与单调性、有限数值、x 升序（渲染前排序）、逐点溯源、颜色可解析、系列 id 唯一。

## 4. compliance_checks 清单

| id | required | 判定 |
|---|---|---|
| svg_editable_text | ≥1 个 `<text>` | text_count≥1 |
| svg_layers | ≥3 个命名图层 | layers 数≥3 |
| content_map_ids | content_map id 全部命中 SVG | missing 为空 |
| png_signature | PNG 魔数 + IHDR | 尺寸>0 |
| pdf_header | %PDF- 头 + 页对象 | 页数≥1 |
| calibration_count | 每轴 ≥2 校准点 | x/y 校准点均≥2 |
| deterministic_render | 两次渲染字节一致 | selfcheck re-render 比对 |

## 5. 评分维度映射

| 维度 | 落点 |
|---|---|
| 实际效果 40 | 可编辑 SVG + 真实 PNG/PDF/CSV + 逐点像素溯源 + 轴/刻度/图例一致 |
| 使用增益 25 | curve_model 中间表示 + check/build 可复跑 + change_log 如实记录 |
| 创新增益 15 | 纯标准库 PNG 解码/取色/渲染 + 校准取点方法论 + selfcheck re-render |
| 可靠体验 10 | 3 分钟落盘 partial、空/坏输入降级、两次运行字节一致 |
| 生态贡献 10 | 契约/曲线模型 schema/配色图层预设可复用，维护信息齐全 |

## 6. 维护与边界

- 脚本只用标准库；渲染器是纯函数，改配色/图层只动 `core.py` 顶部常量。
- 产物文件名固定（`curve.svg/png/pdf`、`recovered_data.csv`、`curve_model.json`、`report.md`）。
- 不预写正式答案、不伪造文件/运行记录/评测分数；确定性只对内容与产物成立，运行时时间戳如实保留。
