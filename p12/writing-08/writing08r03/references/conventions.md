# 数据契约与约定（Conventions）

本文件定义术语库建设 Skill 的输入发现规则、工作稿 schema、七项产物 schema 与 `result.json` 契约。
所有 JSON 均为 UTF-8（读取用 `utf-8-sig` 容错 BOM），落盘用 `ensure_ascii=False`、
`indent=2`、`sort_keys=True`，键序确定，保证重复运行内容一致。

## 1. 目录与路径

| 位置 | 用途 |
|---|---|
| `/input/` | 运行时输入：`case.json`（案例说明与材料清单）、`task.md`（题面）、案例材料（`materials/`、`source-cards/`、`existing-library.json` 等） |
| `/app/work/` | 中间产物：`material_index.json`、`contract_meta.json`、`term_work.json`、校验报告 |
| `/app/output/` | 最终产物：七项交付物 + `result.json` |
| `/skills/weekly-skill/` | Skill 包根目录，脚本用相对路径 `scripts/main.py` 调用 |

脚本缺省参数指向 `/input`、`/app/output`、`/app/work`；本地自检可用 `--input/--output/--work` 覆盖。

## 2. 输入发现（不假设固定文件名）

- 递归扫描 `/input`，跳过隐藏目录与 `__pycache__`；单文件 >2MB 跳过并记入 `skipped`。
- 按文件名分类：`case.json`/`input.json` → case_input；`task.md` → task；`existing-library*` → existing_terms；
  `existing-evidence*` → existing_evidence；`sources.json` → sources；`provenance*` → provenance；
  `brief*` → brief；`change-request*` → change_requests；`source-cards/` 或 `source-card*` → source_card；
  其余 `.json`/`.md`/`.txt`/`.csv` 按内容兜底识别。
- 已知 JSON schema 用确定性遍历抽取记录（字典键排序 + 列表原序），每条记录带 `_from` 定位来源文件。
- 文本材料（来源卡）截取前 60000 字符入索引，供 Agent 阅读。

## 3. 案例类型（case_type）

| 类型 | 判定 | 任务 |
|---|---|---|
| `audit` | 有 `existing-library`/`existing-evidence`，无 change-requests | 核对旧表、逐项问题与修订依据 |
| `build` | 有 `brief` + `sources` + source-cards，无旧表 | 从文献语境建新表 |
| `maintain` | 有 `change-requests` + 旧表 | 补证、修订、扩充，保留旧版本与稳定 ID |
| `unknown` | 无法判定 | 如实标注，按可用材料产出 partial |

## 4. 工作稿 `term_work.json`（Agent 唯一需要维护的文件）

```json
{
  "domain": "多孔材料的气体吸附与孔结构表征",
  "case_type": "build",
  "terms": [],
  "pending": [],
  "sources": [],
  "evidence": [],
  "changes": [],
  "unfinished": [],
  "notes": ""
}
```

- `terms` 条目字段：`term_id`(可空)、`ref`(可选稳定键)、`zh`、`en`、`subfield`、`definition_zh`、
  `definition_en`、`usage_boundary`、`aliases`、`evidence_ids`、`status`、`confidence`、
  `source_type`、`review_status`。
- `sources` 条目字段：`source_id`(可空)、`ref`、`title`、`authors`、`year`、`journal`、`volume`、
  `pages`、`doi`、`language`、`type`、`read_scope`、`status`、`note`。
- `evidence` 条目字段：`evidence_id`(可空)、`ref`、`source_id`/`source_ref`、`term_ids`/`term_ref`、
  `quote`（**逐字**）、`locator`、`read_scope`、`note`。
- `pending` 条目字段：`pending_id`(可空)、`ref`、`zh`、`en`、`reason`、`missing`、`evidence_ids`、`related_term_id`。
- `changes` 条目字段：`change_id`(可空)、`request_id`、`type`、`term_id`/`ref`、`before`、`after`、`reason`、`status`。

### 稳定 ID 与交叉引用

- 装配阶段脚本按确定性排序（来源按 title/authors/year，证据按 source/locator/quote，术语按
  subfield/zh/en，待补证按 zh/en，变更按 request_id/type）补发 `S###`/`E###`/`T###`/`P###`/`CH###`。
- 已提供的唯一 ID 原样保留；重复 ID 视为缺省并补发，避免静默覆盖。
- 交叉引用既可用已提供 ID，也可用 `ref` 稳定键；脚本统一解析为最终 ID。
- 推荐：Agent 为每条记录写 `ref` 键（如 `ssa`、`e-ssa`、`src-guo2020`），让 ID 在增删后仍稳定。

## 5. 七项产物 schema

### terms.json
```json
{
  "schema_version": "1.0.0",
  "domain": "...",
  "terms": [
    {"term_id":"T001","zh":"比表面积","en":"specific surface area","subfield":"孔结构表征",
     "definition_zh":"...","definition_en":"...","usage_boundary":"...","aliases":["..."],
     "evidence_ids":["E001"],"status":"collected","confidence":"confirmed","source_type":"new",
     "review_status":"..."}
  ]
}
```

### pending.json
```json
{"schema_version":"1.0.0","domain":"...","pending":[
  {"pending_id":"P001","zh":"...","en":"...","reason":"无法确认中英对应","missing":["规范表达","证据"],
   "evidence_ids":[],"related_term_id":null}
]}
```

### sources.json
```json
{"schema_version":"1.0.0","domain":"...","sources":[
  {"source_id":"S001","title":"...","authors":"...","year":2020,"journal":"...","doi":"unknown",
   "language":"zh","type":"paper","read_scope":"...","status":"read","note":""}
]}
```

### evidence.json
```json
{"schema_version":"1.0.0","domain":"...","evidence":[
  {"evidence_id":"E001","source_id":"S001","term_ids":["T001"],
   "quote":"……材料原文逐字短引文……","locator":"第X页第X段","read_scope":"摘要+结果","note":""}
]}
```

### changes.json
```json
{"schema_version":"1.0.0","domain":"...","changes":[
  {"change_id":"CH001","request_id":"R001","type":"merge","term_id":"T002",
   "before":{"zh":"...","en":"..."},"after":{"zh":"...","en":"..."},"reason":"...","status":"applied"}
]}
```

### run-log.json
```json
{"case_id":"C03","case_type":"maintain","domain":"...","started_at":"...","finished_at":"...",
 "steps":["read_input","index_materials","build_terms","verify_evidence","check_consistency","seal"],
 "counts":{"terms":7,"pending":1,"sources":9,"evidence":12,"changes":6},
 "unfinished":[],"outputs":{"terms.json":"/app/output/terms.json",...}}
```

### summary.md
人类可读摘要：case_id、case_type、domain、各项计数、术语列表（ID/中英/状态/证据）、待补证理由、未完成部分。

## 6. `result.json` 契约

顶层键 = `case_id` + `output_contract` 全部字段 + 固定附加字段：

```json
{
  "case_id": "C02",
  "status": "complete|partial|insufficient_evidence|input_error|failed",
  "output_contract": {"terms":"terms.json","pending":"pending.json","sources":"sources.json",
                      "evidence":"evidence.json","changes":"changes.json","run_log":"run-log.json","summary":"summary.md"},
  "deliverables": {"terms":"/app/output/terms.json", "...": "..."},
  "summary": {"terms_count":6,"pending_count":1,"sources_count":9,"evidence_count":10,"changes_count":0},
  "sources": [{"source_id":"S001","title":"...","doi":"unknown"}],
  "verification": {"ok":true,"issue_count":0,"issues":[]},
  "consistency": {"ok":true,"issue_count":0,"issues":[]},
  "uncertainty": [],
  "pending_human": [],
  "change_log": [{"ts":"...","step":"init","note":"..."}],
  "errors": [],
  "degradations": [],
  "runtime": {"started_at":"...","finished_at":"...","seconds":null}
}
```

- `output_contract` 以 `case.json` 的 `output_contract` 为准，未定义时用七项产物默认映射；未知键不改名不删除。
- `deliverables` 的值是真实落盘路径；`status` 与实际完成度一致，不得虚标 `complete`。

## 7. status 判定

| 条件 | status |
|---|---|
| 无材料且 case 文件解析失败 | `input_error` |
| 无任何可用材料 | `insufficient_evidence` |
| 七项产物齐备、无悬空引用、无缺字段、无缺口 | `complete` |
| 其余（有部分产物或存在待修问题） | `partial` |
| 脚本异常无法继续 | `failed` |

## 8. 状态字段取值

- 术语 `status`：`collected`（整理者收录）/ `pending` / `merged` / `revised`；评审状态单独存 `review_status`。
- 来源 `status`：`read` / `unread` / `missing` / `access_failed`。
- 概念对应问题：仅当概念确实不对应才记 `concept_mismatch`；未提供记 `missing`，已有未读记 `unread`。
- 证据 `quote` 必须是材料原文字串，取不到标 `[无法解析]` 并进入待补证，不凭文件名/标签补写。
