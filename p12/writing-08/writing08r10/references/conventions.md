# 术语库 schema 与证据溯源规范

本规范定义 7 个交付物 + `result.json` 的字段、枚举与引用关系。所有 JSON 用
`utf-8-sig` 容错读取，单文件 >2MB 跳过并记录。

## 0. 枚举（validate 强制）

- `collection_status`: `collected | verified | needs_revision | proposed`
- `review_status`: `reviewed | unreviewed | disputed`
- `read_status`: `read | unread | missing | access_failed | concept_mismatch`
- `run status`: `complete | partial | insufficient_evidence | input_error | failed`
- `change.type`: `merge | revise | add | verify | deprecate`

`collected` 仅表示"整理者收录"，与学术核验无关；核验结论单独放在
`review_status`，二者不得混用。

## 1. terms.json（术语表）

```json
{"schema_version":"1.0.0","case_id":"...","domain":"...","subdomain":"...",
 "terms":[{"term_id":"T-xxxxxxxx","zh":"...","en":"...","subdomain":"...",
   "definition":"...","usage_boundary":"...","aliases":["..."],
   "evidence_ids":["E-xxxxxxxx"],"collection_status":"collected",
   "review_status":"unreviewed"}]}
```

- `term_id` 稳定：由 `(subdomain|zh|en)` 规范化哈希得到；已有旧表 ID 保留，插入
  新词不改变旧 ID。规范化键另用于去重比对。
- `definition` 必须是"含义 + 使用边界"分开；关键词共现本身不构成定义。
- 缺证据的候选不进 terms，进 pending。

## 2. evidence.json（逐条证据）

```json
{"schema_version":"1.0.0","case_id":"...",
 "evidence":[{"evidence_id":"E-xxxxxxxx","source_id":"S-xxxxxxxx",
   "locator":"source-cards/S01.md#p3","quote":"原文逐字短引文",
   "quote_lang":"zh|en|unknown","read_status":"read","term_ids":["T-xxxxxxxx"],
   "note":"情境摘要"}]}
```

- `quote` 必须是材料原文字串（短摘录），`locator` 给到文件/段落，二者缺一即
  validate 报错；取不到写 `[无法解析]` 并标 `read_status=access_failed`。
- `evidence <-> term` 双向引用：terms.evidence_ids 与 evidence.term_ids 都要回指。

## 3. sources.json（来源索引）

```json
{"schema_version":"1.0.0","case_id":"...",
 "sources":[{"source_id":"S-xxxxxxxx","kind":"paper|book|note|web",
   "language":"zh|en","title":"...","authors":["..."],"year":2023,
   "journal":"...","doi":"...","file":"source-cards/S01.md","sha256":"...",
   "read_status":"read","scope":"source-cards|sources.json"}]}
```

- 来源卡与 `sources.json` 是同一材料的阅读版/结构化版，只计一次来源，不重复计数。
- 元数据缺失写 `unknown`，**禁止杜撰 DOI/年份/卷期**；取不到全文仅用给定元数据。
- `read_status` 区分：未提供 `missing`、已提供未读 `unread`、访问失败
  `access_failed`、概念确实不对应 `concept_mismatch`。

## 4. pending.json（待补证表）

```json
{"schema_version":"1.0.0","case_id":"...",
 "pending":[{"pending_id":"P-xxxxxxxx","candidate_zh":"...","candidate_en":"...",
   "reason":"...","related_evidence_ids":["..."],"action_required":"..."}]}
```

- `reason` 必填，说明为何无法收录（缺来源/概念不对应/访问受限/冲突待核）。
- 待补证表可为空数组，但不得为空则丢字段。

## 5. changes.json（变更记录）

```json
{"schema_version":"1.0.0","case_id":"...","base_version":"v0",
 "changes":[{"change_id":"CHG-xxxxxxxx","request_id":"R001","type":"merge",
   "term_id":"T-xxxxxxxx","field":"en","before":"...","after":"...",
   "merged_into":"T-yyyyyyyy","justification":"...","evidence_ids":["..."]}]}
```

- 保留原始版本与稳定 ID；合并必须记录去向 `merged_into` 与前后值，不得静默删除。
- 人工修订保留原始输出与修订记录（原始输出另存或记在 run-log）。

## 6. run-log.json（运行与维护记录）

```json
{"schema_version":"1.0.0","case_id":"...","mode":"C01|C02|C03",
 "started_at":"...","finished_at":"...","input_summary":{...},
 "steps":[{"ts":"...","step":"...","note":"..."}],
 "tools_used":["..."],"unfinished":["..."],
 "execution_conditions":{"offline":true,"network":"disabled"}}
```

记录公开输入、原始输出、修改记录、执行条件、实际工具与未完成部分。

## 7. result.json（顶层收口）

`case_id` + output_contract 全部字段 + 固定附加字段：

```json
{"case_id":"...","status":"complete|partial|insufficient_evidence|input_error|failed",
 "deliverables":{...7 个文件路径...},"sources":[...],"uncertainty":[...],
 "pending_human":[...],"change_log":[...],"errors":[...],
 "degradations":[...],"validation":{...},"runtime":{...}}
```

- `status` 与完成度一致：validate 全绿且交付物齐备才是 `complete`，否则 `partial`；
  材料不足 `insufficient_evidence`，坏输入 `input_error`。
- `uncertainty` 覆盖全部 `[待确认]/[缺失]/[冲突待确认]/[无法解析]/[待核]` 标记。
- `change_log` 从骨架到成稿每次改动留痕（ts/step/note）。

## 8. 稳定 ID 规则（确定性）

`term_id = T-<md5(norm(subdomain)|norm(zh)|norm(en)) 前 8 位>`；同理
`source_id/evidence_id` 用 `stable_id(前缀, 关键字段)`。同一输入两次运行结果一致，
重跑不漂移、插入不重排。

## 9. 术语收录判定规则（含去重边界）

- **关键词共现 ≠ 定义**：仅在某文献中同时出现中英文串，不足以证明术语对应；必须有上下文
  表明其为同一概念的规范表达（定义句、图注、标题、用法对比），否则进 pending。
- **收录 vs 待补证**：有 `locator + quote + 可核来源` 且概念对应成立才收 terms；任一缺则
  进 pending 并写原因（`missing`/`access_failed`/`concept_mismatch`/`冲突待确认`）。
- **别名**：规范化词形不同但指同一概念（如 孔隙率/孔隙度）记入 `aliases`，不重复建条；
  确属不同概念（如 微孔/介孔 孔径区间不同）不得合并。
- **合并去向**：去重合并必须写 changes（`type=merge`、`merged_into`、before/after、依据），
  保留被合并条目的旧 ID 于 change 记录，不得静默删除。
- **数量目标不硬凑**：条目数以证据为准，达不到数量目标写 run-log.unfinished，不编造。

### 术语判定反例（避免误收）

- 文献中同时出现"孔径 pore size"但语境是并列举例而非下定义 → 进 pending，理由
  `概念不对应`。
- 旧笔记只有中文没有英文、且无学术来源 → 补证英文与来源，否则 pending，理由 `missing`。
- 中英直译对应但学科用法不同（如"活性"在不同领域）→ 以给定材料的领域用法为准，
  跨领域歧义写 usage_boundary。
- 同一论文两个不同入口（DOI 与另一个 URL）指向同一文献 → 合并为一个 source_id，记
  changes（type=merge），不重复计数来源。

## 8a. 确定性与幂等性保证

- `init/normalize/reconcile/emit` 同一输入两次运行结果一致（固定哈希、无随机、无网络）。
- 稳定 ID 与 `merge_proposals` 只由规范化串决定，与执行顺序无关；重跑不产生新 ID。
- 中断后从 working.json 续跑即等价于一次性跑完（骨架已落盘，增量只追加不重排）。


## 10. 逐条回查示例（结构示例，非正式案例）

一条合格术语的回查链：

```text
term  T-3f2a1c9b  "孔隙率 / porosity"
  └─ evidence_ids: [E-77d…]
evidence E-77d…  source_id=S-01…  locator="source-cards/S01.md#p3"
                quote="孔隙率（porosity）定义为孔体积与总体积之比"  read_status=read
  └─ term_ids: [T-3f2a1c9b]   （双向回指）
source  S-01…  title=《…》 kind=paper read_status=read file=source-cards/S01.md
```

复核路径：`result.json` 顶层即可看到全部内容；文件侧 `terms.json → evidence.json →
sources.json` 按 ID 一路追到原文 `locator`。任一环节断裂，`validate` 报悬空引用并降
`partial`。

## 11. 字段速查表（必填 R / 可选 O）

| 表 | 字段 | 类型 | 必/选 | 说明 |
|-|-|-|-|-|
| terms | term_id | str | R | 稳定 ID，旧表 ID 保留 |
| terms | zh / en | str | R | 中文 / 英文规范表达 |
| terms | subdomain | str | R | 子方向 |
| terms | definition | str | R | 简要含义（非关键词共现） |
| terms | usage_boundary | str | R | 使用边界 |
| terms | aliases | list[str] | R | 同概念其他词形 |
| terms | evidence_ids | list[str] | R | 关联证据，非空 |
| terms | collection_status | enum | R | 收录状态 |
| terms | review_status | enum | O | 评审状态，缺省 unreviewed |
| evidence | evidence_id / source_id | str | R | 证据 / 来源 ID |
| evidence | locator / quote | str | R | 具体位置 / 逐字短引文 |
| evidence | quote_lang | str | R | zh/en/unknown |
| evidence | read_status | enum | R | 实际阅读状态 |
| evidence | term_ids | list[str] | R | 反向回指术语 |
| evidence | note | str | O | 情境摘要 |
| sources | source_id / title / read_status | str/enum | R | 来源标识与标题 |
| sources | kind/language/authors/year/journal/doi/file/sha256 | — | O | 元数据，缺失写 unknown |
| pending | pending_id / reason | str | R | 待补证标识与原因 |
| changes | change_id/type/before/after/justification | — | R | 变更留痕 |
| changes | request_id/term_id/field/merged_into/evidence_ids | — | O | 关联与去向 |


