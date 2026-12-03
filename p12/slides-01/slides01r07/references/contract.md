# slides-01 输出契约与证据规范

本文定义 `result.json`、`draft.json` 与 `evidence_map` 的字段语义，供调用方（Agent）与复核者
共同使用。字段名以 `/input/case.json` 的 `output_contract` 为准；本文只规定**补充的信封字段**
与**证据结构**，不改名、不删未知契约键。

## 1. status 取值

| 值 | 含义 | 触发条件 |
|-|-|-|
| `ok` | 主线成立、证据齐全、产物完整 | 每页有 claim/role/evidence，pptx/pdf 均可用 |
| `partial` | 部分完成、可交接但不完整 | 存在缺证据页、渲染未核对、或模板回退 |
| `insufficient_evidence` | 材料不足，无法形成主线 | 空输入、材料不可读、关键证据缺失 |
| `input_error` | 输入不可解析 | case.json 坏 JSON、input 目录缺失 |

status 必须诚实：材料不足就写不足，绝不编造数据或结论。没有 `result.json` 才是 0 分。

## 2. result.json 信封字段

除 `output_contract` 全部键与 `case_id` 外，必须包含：

| 字段 | 类型 | 说明 |
|-|-|-|
| `case_id` | str | 输入标识，缺失回退 `unknown-case` |
| `status` | str | 见上表 |
| `editable_source` | str | 可编辑源文件路径（presentation.pptx） |
| `export_artifact` | str | 渲染预览路径（presentation.pdf） |
| `sources` | list | 去重后的来源清单 `{source_id, kind, locator}` |
| `uncertainty` | list | 不确定点，逐条说明 |
| `pending_human` | list | 需要人工确认/补充的缺口 |
| `change_log` | list | 增量修改记录 `{step, at, note}` |
| `errors` | list | 运行期错误（非致命） |
| `degradations` | list | 降级事项（跳过超大文件、模板回退、字体缺失等） |
| `evidence_map` | list | 页级证据映射，见下 |
| `runtime` | obj | 引擎名 + 耗时秒数 |

`content_map`（若契约无该键）为页级计划列表，每页含 `index/role/claim/title/bullets/`
`speaker_notes/evidence`。

## 3. evidence_map 细粒度结构

```json
{"page_id":3,"role":"result","claim":"一句话主张","title":"页标题",
 "speaker_notes":"过渡/强调/补充，不复读正文","numeric_inference":false,
 "source_conflict":false,
 "evidence":[{"source_id":"materials/paper.pdf","locator":"p7 §3.2 Fig.3",
   "quote":"逐字原文（含数字与单位，未改写）","kind":"figure","fidelity":"verbatim",
   "uncertain":false}]}
```

硬性规则：

1. 每条结论 ≥1 条 evidence；每条 evidence 必有 `source_id`、`locator`、非空逐字 `quote`。
2. `kind` 区分实验证据（`figure`/`table`/`data`/`formula`）与示意图（`schematic`），
   `text`/`appendix`/`other` 用于段落与附录。
3. `fidelity` 标注忠实度：`verbatim`（逐字）、`paraphrase`（改写但事实一致）、
   `numeric_inference`（数值由多处推算）、`inference`（推断）。
4. claim 中的数字+单位必须逐字出现在某条 quote 中，否则该页 `numeric_inference=true`。
5. 同一指标两来源不一致时，两条都记录并在页级标 `source_conflict=true`。
6. 读不出的写 `uncertainty`/`pending_human`，禁止占位假证据。

## 4. 允许的枚举（validate 校验）

- role：`title, agenda, problem, method, result, discussion, limitation, conclusion, reference, appendix, transition`
- kind：`figure, table, data, formula, schematic, text, appendix, other`
- fidelity：`verbatim, paraphrase, numeric_inference, inference`

## 5. 鲁棒性行为（退出码与产物）

| 场景 | 退出码 | result.json | 备注 |
|-|-|-|-|
| 正常 | 0 | status 按完成度 | 全部契约键回填 |
| 空输入目录 | 0 | `insufficient_evidence` | 列 uncertainty |
| 坏 JSON / 坏编码 | 0 | `input_error` 或 `partial` | errors/degradations 记录，继续处理其余材料 |
| 缺输入目录 | 0 | `input_error` | 仍落盘 result.json |
| 缺参数 | 0 | 用缺省 `/input`、`/app/output` | `--help` 说明全部参数 |
| 超大材料 >2MB | 0 | 跳过并记 degradations | 不读入内存 |
| 模板缺失/损坏 | 0（build 回退） | degradations 记录回退原因 | 仍产出可编辑 pptx |
| 写盘失败 | 非 0 | 尽力写最小合法结果 | 不崩进程 |
| 校验不过 | 1 | errors 记录 findings | 业务性失败 |
| 意外异常 | 2 | errors 记录异常 | 兜底捕获 |
