# 输出契约与证据溯源规范（Conventions）

本文件定义本 Skill 的 result.json 完整 schema、逐项判定字段、证据溯源（locator + 逐字
quote）、状态码与复现字段。SKILL.md 引用本文档；脚本 `scripts/main.py` 按本文档校验。

## 1. result.json 顶层 schema

```json
{
  "case_id": "C01",
  "status": "complete",
  "deliverables": [ "/app/output/result.json" ],
  "result": [ { "…": "逐项判定，见 §2" } ],
  "evidence": [ { "…": "证据索引，见 §3" } ],
  "sources": [ { "locator": "…", "char_count": 0, "text_sha256": "…" } ],
  "uncertainties": [],
  "uncertainty": { "conflicts": [], "missing": [], "unresolved": [] },
  "pending_human": [],
  "change_log": [ { "ts": "…", "step": "…", "note": "…" } ],
  "version_limits": { "model": "…", "seed": "…", "input_sha256": "…", "runtime_seconds": 0 },
  "errors": [],
  "degradations": []
}
```

字段语义：

- `case_id`：固定案例编号（C01/C02/C03，开发案例 P01）；来自 `/input/case.json` 的
  `id`/`case_id`，缺省按输入文件名 `C0X` 前缀推断，再缺省 `unknown`。
- `result`：主结果，逐项判定列表（见 §2），是 R1—R4 的评分载体。
- `evidence`：证据索引，每条与 `result` 一一对应，给出 locator + 逐字 quote + basis。
- `deliverables`：主产物清单（文件路径列表），本题主产物为 `/app/output/result.json`。
- `status`：`complete | partial | insufficient_evidence | input_error | failed`，含义见 §4。
- `uncertainties`：题目统一字段，未报告/冲突/权限/适用边界，逐条字符串。
- `uncertainty`：结构化分桶（conflicts/missing/unresolved），与 `uncertainties` 互补。
- `pending_human`：需人工确认项。
- `change_log`：每次改动留痕（ts/step/note），从骨架到成稿。
- `version_limits`：复现元数据（S4），记录模型、随机种子、输入 SHA-256、运行秒数。
- `errors` / `degradations`：脚本异常与降级原因。

> 硬规则：`case_id / result / evidence / status / uncertainties` 是题目统一字段，不得改名或
> 删除；`output_contract` 中出现的任何额外键必须原样回填，缺值给 `null`/`[]`。

## 2. result[] 逐项判定字段

每项对应一个输入候选，编号必须与输入一致（如 `C01-1`）：

| 字段 | 必填 | 语义 | 对应评分 |
|-|-|-|-|
| `candidate_id` | 是 | 候选编号，与输入锚点一致 | R4 |
| `verdict` | 是 | 严格二元：`应修改` 或 `应保留` | R1 |
| `observed_features` | 是 | 观察到的表达特征（普通语言，如“比较句”“编号结构”“强调语”“连接词”） | R4 |
| `contextual_function` | 是 | 该表达在当前语境中的功能（如“限定因果”“承载方法顺序”“纯连接”） | R2（15） |
| `evidence` | 是 | `{locator, quote, context_quote}`，见 §3 | R2（10） |
| `handling_direction` | 是 | 处理方向：应修改→只清理的对象及不可丢失信息；应保留→必须保护的定义/条件/方法顺序/证据边界/章节功能 | R3 |
| `protected_info` | 条件必填 | `应保留` 时必填，说明保护内容 | R3/S2 |

> 禁止字段：`rewrite`/`改写`/`替换为` 等改写稿字段；本题不改写原文，脚本检测到即报错。

## 3. 证据溯源（locator + 逐字 quote）

- `locator`：材料位置，如 `docx:C01_固定案例.docx#p12`、`case.json#manuscript`、
  `paragraph#3`。必须能指回原文。
- `quote`：候选表达的**逐字原文**，不得改写、不得概括、不得凭记忆补写。脚本用规范化
  （去空白）子串比对验证 quote 是否出现在输入材料中；取不到逐字文本时写空串并在
  `pending_human`/`uncertainties` 标注，不硬填。
- `context_quote`：候选所在完整句，用于语境功能判断的相邻依据；`context_before` /
  `context_after` 由脚本在 context_index 中提供（±2 句）。
- `basis`（顶层 evidence 索引）：该判定的一句话依据，指向 quote 中承担该功能的部分。

**形式命中 ≠ 编辑问题**：脚本命中某种形式（比较句/编号/强调语）只说明“该表达被圈出”，
不构成判定结论；判定必须回看 quote 所在句与相邻句，确认该表达是否承担实质学术功能。

## 4. status 状态码

| 值 | 含义 | 何时使用 |
|-|-|-|
| `complete` | 成功 | 全部候选已判定、字段齐全、quote 逐字可回查、无越界、无悬空 |
| `partial` | 部分完成 | 部分候选缺判定/缺依据/缺保护说明，或存在待核项 |
| `insufficient_evidence` | 无法判断 | 无候选清单/无材料/无逐字文本，无法执行逐项判定 |
| `input_error` | 失败（输入错误） | case.json 坏 JSON、缺输入目录等，且无候选可判 |
| `failed` | 失败（运行错误） | 脚本/运行异常导致产物不可用 |

status 必须诚实：`init` 落盘为 `partial`，仅在 `evidence` 与 `check` 全过且无 issues 时
由 `merge` 提升为 `complete`。

## 5. 复现与记录（S4）

- 加载方式：Skill 装到 `/skills/weekly-skill`，脚本用相对路径 `scripts/main.py` 调用，
  只用 Python 标准库，无第三方依赖。
- 运行入口：`python3 scripts/main.py init --input /input --output /app/output --work /app/work`。
- 输入指纹：`version_limits.input_sha256` 记录合并后材料文本的 SHA-256；候选清单与材料
  文本写入 `work/context_index.json`，用于把冻结输入、运行记录与输出关联。
- 随机设置：判定由模型完成，`version_limits.seed` 记录实际随机设置（未知填 `unknown`）。
- 完成与异常状态定义见 §4；所有异常写入 `errors`/`degradations`，不静默。

## 6. Word 锚点读取

脚本用标准库 `zipfile` + `xml.etree.ElementTree` 直接解析 `.docx` 的 `word/document.xml`，
识别黄色高亮 run（`w:highlight` 值为 `yellow`/`FFFF00`），把连续高亮 run 合并为候选 span，
并按段落定位。若输入另有显式候选清单（`candidates`/`candidate_list` 等键），以清单为准，
高亮仅作上下文回查；两者都缺时标 `insufficient_evidence`。
