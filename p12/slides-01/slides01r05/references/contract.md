# slides-01 输出契约与字段规范

本文件定义 `result.json` 的字段语义与降级规则。运行时以 `/input/case.json` 中的
`output_contract` 为准；本文件只解释本 Skill 额外追加的信封字段。

## 1. result.json 结构

```json
{
  "case_id": "字符串，来自 /input/case.json",
  "...output_contract 的全部键...": "逐键回填，缺值 null/[]，不改名不删键",
  "status": "ok | partial | insufficient_evidence | input_error",
  "sources": [],
  "evidence_map": [],
  "uncertainty": [],
  "pending_human": [],
  "change_log": [],
  "errors": [],
  "degradations": [],
  "exceptions": [],
  "runtime": {"started_at": "", "seconds": null, "model_requests": null, "updated_at": ""},
  "artifacts": {"editable_source": "", "export_artifact": ""}
}
```

## 2. 契约键回填规则（升级点）

`scaffold` 只占位，`finalize` 按语义回填真实产物。字段名识别忽略大小写：

| 契约键语义 | 回填值 |
|-|-|
| editable_source / pptx / source_file | presentation.pptx 路径 |
| export_artifact / pdf / preview / render | presentation.pdf 路径 |
| content_map / outline / slides_map | 每页 {page_id,title,role,claim,points,speaker_notes} |
| evidence_map / evidence / sources_map | 每页 {page_id,role,claim,evidence,numeric_inference} |
| speaker_notes / notes / script | {page_id: 备注文本} |
| compliance_checks / checks | 自检结论列表 |
| sources | 材料来源去重列表 |
| change_log | append-only 修改记录 |

未能语义映射的契约键保持 `null` 并写入 `uncertainty`，绝不编造。

## 3. 状态机

| status | 触发条件 |
|-|-|
| ok | 主线、证据、产物、契约键全部齐备，PDF 页数一致 |
| partial | 已交付可交接结果，但有缺口/待补 |
| insufficient_evidence | 材料不足以形成主线（列缺口，不填充示例） |
| input_error | /input 缺失、坏 JSON、无可用材料 |

## 4. 证据对象规范

```json
{"source_id":"materials/paper.pdf",
 "locator":"p7 §3.2 Fig.3",
 "quote":"逐字原文（含数字与单位，未改写）",
 "kind":"figure|table|data|schematic|equation|section|page|caption|supplement|quote",
 "fidelity":"verbatim|paraphrase|numeric_inference|inference",
 "uncertain":false}
```

- `quote` 必须逐字、非空；claim 中的数字+单位必须逐字出现在 quote，否则 `numeric_inference=true`。
- `kind` 区分实验证据（figure/table/data）与示意图（schematic），防止把示意当数据。
- 同一指标两来源冲突：两处都记并标 `source_conflict`；缺失标 `uncertainty`/`pending_human`。

## 5. change_log（append-only）

每项 `{ts, step, action, fields_changed, reason}`。规则：

- 只追加，不覆盖、不删除历史条目；
- `scaffold` 写首条（partial 骨架），`finalize` 写合并条；
- Agent 每次直接重写 result.json 时，必须同步追加一条说明改了什么、为什么改。

## 6. 页级结构规范（draft.json）

```json
{"slides":[{
  "index":1,"title":"≤12 字","role":"question",
  "claim":"一句话主张","points":["要点1","要点2"],
  "evidence":[{"source_id":"","locator":"","quote":"","kind":"","fidelity":""}],
  "speaker_notes":"过渡/强调/补充，不复读正文","numeric_inference":false
}]}
```

`role` 允许：`agenda,title,background,question,problem,method,result,discussion,limitation,conclusion,summary`。
单页要点 ≤5 条、每页 ≤1 个主图/表；页序按 问题→方法→结果→讨论→结论。
