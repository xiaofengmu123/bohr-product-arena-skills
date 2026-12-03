# 契约与规范（Conventions & Schema）

本文件定义本 Skill 的输入/输出契约、证据分级、标记语法与不确定性编码。脚本
`scripts/core_impl.py` 按此规范校验；SKILL.md 的执行流程以本文件为权威 schema。

## 1. result.json 顶层 schema

`/app/output/result.json` 顶层键 = `case_id` + **output_contract 全部字段** +
固定附加字段。`output_contract` 以 `/input/case.json` 的 `output_contract`
为准；未定义时默认三个字段 `deliverable`、`fact_source_map`、`version_limits`。
未知键不改名、不删除，缺值给 `null` / `[]`。

| 键 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 来自 case.json 的 `id`/`case_id`/`armiId`/`challenge_id`，缺省用文件名 |
| `deliverable`（或契约字段） | any | 主产物；`manuscript.md` 已产出时填文件名，未产出为 `null` |
| `fact_source_map` | object | `claim_id → {locator, quote, grade}` |
| `version_limits` | object | 改动差异、缺口、待确认项与可编辑性边界 |
| `status` | string | `complete / partial / insufficient_evidence / input_error / failed` |
| `sources` | array | 每条事实/引用的来源（材料 locator + 文献条目） |
| `uncertainty` | array | 缺口、冲突、降级、裸数字、未覆盖标记，每条含 code/item/why |
| `pending_human` | array | 需人工确认项（待确认/待核） |
| `degradations` | array | 解析失败、坏文件、超长、缺软件的降级账本 |
| `errors` | array | 读取/解析错误 |
| `change_log` | array | `{ts, step, note}`，每次改动留痕 |
| `runtime` | object | 生成时间、输入/输出目录 |

## 2. status 语义（诚实，不虚标）

- `complete`：deliverable 已产出，无悬空标记、无缺 trace、无缺口、无未覆盖标记。
- `partial`：有可用产物但有缺口/冲突/待确认项；**默认状态**。
- `insufficient_evidence`：输入材料为空或不足以产出任何事实性内容。
- `input_error`：case.json/task.md 坏 JSON、坏编码等输入错误。
- `failed`：脚本级异常且未留下可用产物。

## 3. 证据分级（grade，本包的核心新增）

每条 claim 除 `locator + quote` 外必须标注 `grade`，把“逐字引用”与“材料未报告/
推断”明确分开，避免把所有断言伪装成可溯源：

| grade | 含义 | 是否允许进入正文 |
|-|-|-|
| `verbatim` | 数值/单位/结论为材料逐字引用，quote 必须与材料原文字串一致 | 是 |
| `paraphrase` | 以材料为据的改写，quote 给原句，正文不得增改数值 | 是 |
| `inferred` | 由材料合理推断（如汇总、换算），须在正文或 limitations 说明推断依据 | 是，需显式说明 |
| `not_reported` | 材料未报告该事实，正文应标 `[待确认]`/`[缺失]`，不得硬填 | 否（仅占位标注） |
| `conflict` | 多来源口径冲突，正文并列各方 + 标 `[冲突待确认]` | 是，需并列 |

## 4. 标记语法

- 事实溯源：`[S:claim_id]`，claim_id 形如 `c1`、`fig3_units`（字母数字下划线连字符）。
- 引用：`[C:key]`，文末参考文献区以行首 `[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI` 定义。
- 缺口/冲突显式标记：`[缺失]`、`[待确认]`、`[冲突待确认]`、`[无法解析]`、`[待核]`。
- 每条 `[C:key]` 必须真正支撑所在句（无装饰性引用）；`[S:claim_id]` 必须能在
  `fact_source_map` 中找到 locator + quote + grade。

## 5. locator 约定

- 文本：`materials/notes.md#L12`（行号）或 `#L12-L20`（区间）。
- PDF：`materials/paper.pdf#page3`（页码）；解析失败用 `#unparsed`。
- 图片/表格：`materials/fig1.png#ocr` 或 `#region`（描述性锚点）。
- 表格单元格：`materials/t1.csv#row3:col4`。

## 6. 不确定性/降级编码（uncertainty / degradations）

每条含 `code + item + why`，可加 `mitigation`；code 取：

| code | 含义 |
|-|-|
| `MISSING` | 材料缺口（缺图注、缺样本量、缺字段） |
| `CONFLICT` | 多来源口径冲突 |
| `NO_FULLTEXT` | 文献取不到全文，仅用给定元数据 |
| `UNPARSED` | PDF/图片解析失败 |
| `TOO_LONG` | 材料超长，仅按可用部分处理 |
| `BARE_NUMBER` | 稿件中出现未挂 `[S:]` 的数值 |
| `NO_TRACE` | claim 缺 locator 或 quote |
| `UNDEFINED_CITE` | `[C:key]` 未在文末定义 |
| `UNCOVERED_FLAG` | 缺口标记未在 uncertainty/pending_human 覆盖 |
| `UNREADABLE_FILE` / `EMPTY_FILE` | 文件不可读/为空 |

## 7. 硬约束

- 不补造数据：缺数据标 `[缺失]`/`[待确认]`/`not_reported`，不凭文件名或领域标签补写。
- 不杜撰 DOI/卷期/页码：取不到写 `unknown`。
- 脚本只用 Python 标准库，路径相对调用 `scripts/main.py`。
