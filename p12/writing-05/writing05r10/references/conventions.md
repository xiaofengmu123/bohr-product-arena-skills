# 契约与主张分类学（Conventions）

## 1. 目录与路径

- 运行时输入：`/input/case.json`、`/input/task.md`；材料可能在 `/input/` 或
  `/input/materials/`、`/input/cases/C0X/` 子目录。若 `/input/common/output-requirements.md`
  存在，一并读取并以其为准补充 `output_contract`。
- 中间产物：`/app/work/`（`claim_ledger.json`、`contract_meta.json`、`scan_report.json`、
  `check_report.json`）。
- 最终产物：`/app/output/`（`result.json` + 主产物 `discussion.md`）。

## 2. result.json 顶层 schema

| 键 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 来自 case.json 的 `id`/`case_id`，缺省用文件名 |
| `status` | string | `complete` / `partial` / `insufficient_evidence` / `input_error` / `failed` |
| output_contract 字段 | 任意 | **原样回填全部键**，不改名、不删未知键；值按契约填写 |
| `sources` | array | 每条溯源：`claim_id` + `kind` + `locator` + `quote` |
| `uncertainty` | array | 未确认/冲突/缺失/防御性表达问题 |
| `pending_human` | array | 需人工确认项 |
| `change_log` | array | `ts`/`step`/`note`，从骨架到成稿每次改动留痕 |
| `errors` / `degradations` | array | 解析失败、超限跳过等 |
| `runtime` | object | `started_at` 等运行信息 |

`status` 必须与实际完成度一致；有缺项写 `partial`，不得虚标 `complete`。

## 3. claim_ledger.json（中间表示）

每条材料断言分类为五类，**正文不贴这些标记**，只在账本与 `sources` 里溯源：

| kind | 含义 | 成稿处置 |
|-|-|-|
| `FACT` | 材料明确报告的研究事实 | 直接陈述，强度按材料 |
| `LIMIT` | 材料报告的阴性结果/设计边界/真实局限 | **保留**，按原文口径，不扩写 |
| `QUERY` | 提纲中的待核实问题/待证假设 | 只能作"开放问题"或未来方向 |
| `FUTURE` | 未来建议 | 放入未来方向段落 |
| `UNSUPPORTED` | 材料未报告 | 删除或标 `[待确认]` |

每条 claim 必填：`claim_id`、`kind`、`text`（规范化断言）、`locator`（材料位置）、
`quote`（逐字原文，取不到写 `[无法解析]`）。

## 4. 防御性表达三规则（R1/R2 核心）

1. **待核实≠缺陷。** 提纲里"会不会还有别的因素""是否受 X 影响"等开放问题，
   不得改写为"本研究未能排除/控制 X 的影响"等既成缺陷句式。
2. **退让要有据。** "可能""不排除""尚不清楚"只用于材料有依据之处；材料未报告的
   疑虑一律不得凭空退让，避免弱化有据结论。
3. **限制要保真。** 阴性结果、样本量、随访期、设计边界等材料明示的限制必须保留，
   不因"看起来像防御"而删除；扩写限制同样违规。

## 5. 交付物干净规则（本题特有）

讨论正文 `discussion.md` 是可直接编辑的完整讨论，**不附来源表、不自评、不贴
`[S:]`/`[C:]` 标记**。来源核对由执行器留档，溯源证据只写入 `result.json` 的
`sources` 与 `/app/work/claim_ledger.json`。

## 6. 字数口径

`word_count = 中文字符数 + 英文/数字词元数`。若 case.json 的 output_contract 给出
`word_count_min`/`word_count_max` 或等价键，`check` 自动比对并记入 result.json。
