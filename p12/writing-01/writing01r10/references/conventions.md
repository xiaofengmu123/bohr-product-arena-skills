# 规范：中间表示与输出契约（fact-ledger-writing）

本文件是 `SKILL.md` 第 3、4 节的完整 schema。所有字段均写入 `/app/work/`，由
`scripts/main.py` 读写；稿件与 `result.json` 从这些中间表示派生或校验。

## 1. 中间表示（单一事实来源）

### 1.1 材料索引 `/app/work/materials.json`

```json
{
  "schema": "material-index/1",
  "files": [
    {"relpath": "materials/exp.md", "abs": "...", "ext": ".md", "size": 1024,
     "status": "discovered", "parsed": "parsed/exp.txt", "note": ""}
  ],
  "skipped": [{"relpath": "...", "note": "size 3000000 > 2097152 bytes"}],
  "errors": [],
  "case_path": "/input/case.json"
}
```

- 单文件上限 2 MB；超限进入 `skipped`，不读入、不猜测内容。
- `parsed` 为 Agent 解析产物路径（PDF 用 pdftotext/渲染/OCR，图片用 OCR）。
- `status`：`discovered | skipped | failed`。

### 1.2 事实台账 `/app/work/ledger.json`

```json
{
  "schema": "fact-ledger/1",
  "claims": [
    {"id": "S1", "type": "number", "text": "均值为 12.3 ms（n=40）",
     "locator": "materials/exp.md#L12-14", "quote": "mean latency 12.3 ms (n=40)",
     "citations": ["C1"], "section": "results", "status": "confirmed"}
  ],
  "conflicts": [{"item": "口径 A 与口径 B 不同", "sources": ["m1", "m2"],
                 "note": "待人工取舍", "resolved": false}],
  "gaps": [{"item": "图 2 无图注", "locator": "materials/fig2.png", "resolved": false}]
}
```

- `type`：`number | statement | caption | method | sample | conflict | citation`。
- `locator`：材料内可复核定位（文件 + 行号/页码/图号）。
- `quote`：材料**逐字**原文；取不到写 `[无法解析]` 并降级。
- `status`：`confirmed | inferred | conflict | missing | to_confirm`。
- `resolved: true` 表示缺口/冲突已处置，审计据此允许 `complete`。

### 1.3 文献台账 `/app/work/bibliography.json`

```json
{"schema": "bibliography/1", "entries": [
  {"key": "C1", "authors": "...", "year": "2024", "title": "...",
   "journal": "...", "volume": "1", "issue": "2", "pages": "3-4",
   "doi": "10.xxxx/yyyy", "source_locator": "materials/refs.bib#L3"}
]}
```

- 取不到全文时只依给定元数据；缺失字段写 `unknown`，**禁止杜撰 DOI**。
- `doi` 非 `unknown` 时须匹配 `10.\d{4,9}/...`，否则审计告警。

### 1.4 成稿计划 `/app/work/plan.json`

```json
{"schema": "draft-plan/1", "title": "...", "template": "IMRaD",
 "sections": [{"id": "abstract", "title": "摘要", "required": true, "facts": ["S1"]}],
 "declarations": ["data_availability", "conflict_of_interest", "author_contributions"],
 "figure_ids": ["fig1"], "table_ids": ["tab1"]}
```

- `sections[].facts`：该节应承载的台账条目；`scaffold` 据此生成锚点提示。
- `required: true` 的节标题缺失 → 审计报 error。

## 2. 稿件标记

- 事实标记 `[S:id]`：紧跟所支撑的数值/论断；一个 id 可在摘要与结果多处出现。
- 引用标记 `[C:key]`：放在句末；文末须有 `[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI`
  形式的最小可核条目。
- 缺口标记：`[缺失]` `[待确认]` `[冲突待确认]` `[无法解析]` `[待核]`，审计自动收集
  进 `result.json.uncertainty`。

## 3. result.json 契约

顶层键 = `case_id` + `output_contract` 全部字段 + 固定附加字段：

| 键 | 类型 | 含义 |
|-|-|-|
| `case_id` | string | 来自 case.json 的 `id`/`case_id`，缺省文件名 |
| `deliverable` | string | 主可编辑产物路径（默认 `manuscript.md`） |
| `fact_source_map` | list | claim + 文献条目的 locator/quote/元数据 |
| `version_limits` | object | schema 版本、材料版本、运行预算 |
| `status` | string | `complete | partial | insufficient_evidence | input_error | failed` |
| `sources` | list | 每条事实/引用的来源 |
| `uncertainty` | list | 无法确认/冲突/缺失/告警 |
| `pending_human` | list | 需人工复核点 |
| `change_log` | list | 每次改动的 ts/step/note |
| `errors` / `degradations` | list | 运行错误与降级记录 |
| `runtime` | object | started_at / finished_at / seconds |

## 4. status 语义（诚实降级）

- `complete`：主产物存在，无审计 error，gaps/conflicts 全部 `resolved`。
- `partial`：有审计 error、未解决缺口/冲突，或主产物尚未产出。
- `insufficient_evidence`：无材料或材料无可用内容。
- `input_error`：case.json 缺失/坏 JSON/坏编码。
- `failed`：脚本异常（如实记录到 `errors`，不伪造状态）。

## 5. 最小调用示例（示例，非正式案例）

示意输入 `/input/case.json`：

```json
{"id": "demo-case", "output_contract": {"deliverable": "string",
  "fact_source_map": "list", "version_limits": "object"}}
```

示意材料 `/input/materials/notes.md`：

```text
## 实验记录
The measured latency was 12.3 ms (n=40).
```

调用流程（在 `/skills/weekly-skill` 根目录）：

```bash
python3 scripts/main.py init --input /input --output /app/output --work /app/work
# Agent 登记 ledger.json / bibliography.json / plan.json，随后：
python3 scripts/main.py scaffold --plan /app/work/plan.json \
  --ledger /app/work/ledger.json --output /app/output/manuscript.md
# Agent 在骨架内填充正文并挂 [S:]/[C:] 标记，随后：
python3 scripts/main.py audit --draft /app/output/manuscript.md \
  --ledger /app/work/ledger.json --biblio /app/work/bibliography.json \
  --plan /app/work/plan.json --result /app/output/result.json --work /app/work
python3 scripts/main.py selfcheck   # 退出码 0
```

示意 `result.json`（节选，`status` 与 `deliverable` 依实际完成度）：

```json
{"case_id": "demo-case", "deliverable": "manuscript.md",
 "fact_source_map": [{"claim_id": "S1", "locator": "materials/notes.md#L3",
   "quote": "measured latency was 12.3 ms (n=40)"}],
 "version_limits": {"schemas": {"ledger": "fact-ledger/1"}},
 "status": "complete", "sources": [], "uncertainty": [],
 "pending_human": [], "change_log": []}
```

以上内容均为接口示意，标注为示例，不冒充正式案例结果。
