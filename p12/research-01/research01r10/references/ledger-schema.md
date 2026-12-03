# 账本记录模式与 result.json 字段参考

本文档定义 `/app/work/ledger.jsonl` 的记录契约，以及 `render` 如何把记录投影到 `/app/output/result.json`。账本是唯一事实源：改内容永远 `append`，不改 result.json。

## 一、账本记录类型

每行一个 JSON 对象，必有 `type` 字段，`ts` 由 `append` 自动补记（ISO-8601 UTC）。`append` 会在写入前校验必填字段与枚举值，非法记录拒绝写入并返回 `ok: false`。

### meta（元信息覆盖）

```json
{"type": "meta", "case_id": "…", "product_type": "synthesis",
 "question": "…", "summary": "…", "status": "partial"}
```

- `product_type` ∈ {synthesis, screening, trend, proposal}，缺省 synthesis。
- `status` 是可选覆盖；不写则由 `infer_status` 依据内容推导。

### field（回填任意顶层字段）

```json
{"type": "field", "key": "summary", "value": "…"}
```

用于回填 `output_contract` 中的字段或任何顶层键；`value` 可为任意 JSON 值。

### subquestion（子问题）

```json
{"type": "subquestion", "id": "SQ1", "text": "…",
 "depends_on": [], "search_query": "…"}
```

- `id` 固定、可复跑；`depends_on` 列出前置 SQ id；`search_query` 为该子问题对应检索式。

### search（工具调用留痕）

```json
{"type": "search", "id": "S1", "subquestion": "SQ1", "action": "parse",
 "params": {"file": "materials/a.pdf"}, "result": "…", "status": "ok", "retries": 0}
```

- `action` 记录检索/抓取/PDF 解析/表格抽取/计算等动作；`params` 与 `result` 保留输入参数与返回摘要，使复跑可追溯。

### source（来源登记）

```json
{"type": "source", "id": "SRC1", "path": "materials/a.pdf", "kind": "pdf", "note": "…"}
```

### evidence（证据卡片，溯源硬要求）

```json
{"type": "evidence", "id": "E1", "subquestion": "SQ1",
 "source": "materials/a.pdf",
 "locator": {"unit_type": "para", "unit_id": "p3 §2.2"},
 "quote": "逐字引用片段",
 "claim": "支持的论断",
 "judgment": "supports",
 "reason": "理由",
 "conclusion_ids": ["C1"]}
```

- `locator.unit_type` ∈ {page, section, table, para, figure, row, cell, other}；`unit_id` 为可定位的段落/页码/表号。
- `quote` 必须逐字取自 `source`；若材料是 PDF，`source` 应指向 `/app/work/extracts/` 下的文本抽取产物，原 PDF 仅在 `sources` 登记。
- `judgment` ∈ {supports, partial, unsupported, conflicts, extraction_failed}。

### conclusion（结论）

```json
{"type": "conclusion", "id": "C1", "text": "结论句",
 "evidence_ids": ["E1"], "strength": "established"}
```

- `strength` ∈ {established, inferred, conjectural}；`evidence_ids` 必须命中已存在的证据 id。

### conflict（冲突证据）

```json
{"type": "conflict", "source_a": "…", "source_b": "…",
 "issue": "冲突点", "resolution": "并列记录 / 无法裁定"}
```

- 无法裁定时 `resolution` 写“无法裁定”，并在 `gap` 或 `undetermined` 中说明；禁止静默择一。

### gap（研究空白）

```json
{"type": "gap", "what": "缺什么", "why": "为何缺", "needed": "需补什么"}
```

## 二、投影规则（ledger → result.json）

1. `meta` 覆盖 `case_id` 与 `research_product.type/question/summary`；`field` 写任意顶层键。
2. `subquestion` → `decomposition[]`；`search` → `search_log[]`；`source` → `sources[]`。
3. `evidence` → `evidence_matrix[]`；`conclusion` → `research_product.conclusions[]`。
4. `conflict` → `uncertainty.conflicts[]`；`gap` → `uncertainty.gaps[]`。
5. 各列表按 `id` 升序排序，保证同一账本两次 `render` 得到相同布局。
6. `status` 由 `meta.status` 覆盖，否则由 `infer_status` 推导；`runtime_seconds` 取 `run_state.started_at` 到当前时间。

`infer_status` 规则：无证据且无结论 → `insufficient_evidence`；存在 `extraction_failed` 或无结论/有 `undetermined`/有无裁定的冲突/有 `pending_human` → `partial`；否则 `ok`。

## 三、result.json 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 来自 case.json 的 case_id/caseId/id/armiId |
| `status` | string | ok / partial / insufficient_evidence / input_error |
| `research_product` | object | type/question/summary/conclusions |
| `evidence_matrix` | list | 证据卡片，每条带 locator + quote |
| `decomposition` | list | 子问题（含依赖与检索式） |
| `search_log` | list | 工具调用留痕（参数+返回+状态） |
| `uncertainty` | object | conflicts/biases/gaps/undetermined |
| `sources` | list | 来源登记 |
| `pending_human` | list | 待人工确认项 |
| `change_log` | list | 变更记录（init/append/render/finalize） |
| `limitations` | list | 局限与降级说明 |
| `errors` | list | 异常记录 |
| `degradations` | list | 降级记录（截断/编码/解析失败） |
| `runtime_seconds` | number | 运行耗时 |
| （`output_contract` 字段） | any | 原样回填，缺值 null/[] |

## 四、校验码（selfcheck 输出）

| 码 | 级别 | 含义 |
|---|---|---|
| V1 | error | result 不是 JSON 对象 |
| V2 | error/warn | case_id 缺失/非字符串/为空 |
| V3 | error | status 不在允许集合 |
| V4 | error | output_contract 字段缺失 |
| V5 | warn | conclusions 为空 |
| V6 | error | 证据矩阵结构错或证据缺 locator/quote |
| V7 | error/warn | 结论 evidence_ids 空或引用不存在证据 |
| V8 | warn | decomposition 子问题 <2 |
| V9 | warn | search_log 为空 |
| V10 | warn/error | conflicts/uncertainty 结构不完整 |
| V11 | error/warn | quote 逐字回源失败（not_found=error，source_unreadable=warn） |
| V12 | warn | 无研究空白/pending_human |
| V13 | error/warn | sources/change_log/runtime_seconds 缺失 |

`结论: PASS` 要求不存在 error 级问题；warn 级仅提示不阻断，但会让 `status` 保持 `partial`（除非已显式 `meta.status=ok` 且确有证据支持）。

## 五、逐字回源校验细节

`verify_quote` 的判定顺序：

1. `quote` 为空 → `empty`（等价 error）。
2. 逐次尝试 `source` 原路径、`input_dir/source`、`work_dir/source`、`work_dir/extracts/<basename>` 中的文本文件（扩展名 ∈ TEXT_EXTS）。
3. 找到可读文本后先做**精确子串**匹配，再做**空白折叠**后的子串匹配（容忍 PDF 换行差异）。
4. 命中 → `verified`；未命中 → `not_found`（error）；无任何可读文本 → `source_unreadable`（warn，需在 `degradations` 说明）。

因此：证据 `source` 应指向**可读文本路径**；PDF 解析产物统一写 `/app/work/extracts/` 并以该产物为 `source`。
