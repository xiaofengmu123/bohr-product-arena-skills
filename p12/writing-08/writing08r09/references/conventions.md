# 术语库建设规范与检查清单（Conventions & Checklist）

本文件是 SKILL.md 的字段口径与规则细则，脚本（`core_impl.py`）按同一套枚举实现；
两侧如有出入，以本文件为唯一口径，改后必须重跑 `scripts/main.py selfcheck`。

## 1. 状态与枚举（脚本硬编码校验）

| 枚举 | 取值 |
|---|---|
| result.status | `complete` \| `partial` \| `insufficient_evidence` \| `input_error` \| `failed` |
| 阅读状态 reading_status | `read` \| `unread` \| `missing` \| `access_failed` \| `concept_mismatch` |
| 术语状态 term.status | `collected` \| `pending` \| `merged` \| `deprecated` |
| 评审状态 review_status | `verified` \| `to_verify` \| `disputed` \| `not_reported` |
| 待补证原因 pending.reason | `missing` \| `unread` \| `access_failed` \| `concept_mismatch` \| `insufficient_evidence` \| `disputed` |

`collected` 表示整理者已收录；评审状态单独记 `review_status`，二者不得混为一谈。
`concept_mismatch` 仅表示中英概念确实不对应，与 `missing`/`unread`/`access_failed` 严格区分。

## 2. result.json（顶层契约）

```json
{
  "case_id": "C01",
  "case_type": "C01|C02|C03|unknown",
  "domain": "多孔材料的气体吸附与孔结构表征",
  "status": "complete",
  "outputs": {
    "terms":     {"file": "terms.json",     "path": "...", "status": "present", "count": 6},
    "pending":   {"file": "pending.json",   "path": "...", "status": "present", "count": 1},
    "sources":   {"file": "sources.json",   "path": "...", "status": "present", "count": 8},
    "evidence":  {"file": "evidence.json",  "path": "...", "status": "present", "count": 8},
    "changes":   {"file": "changes.json",   "path": "...", "status": "present", "count": 2},
    "run_log":   {"file": "run-log.json",   "path": "...", "status": "present", "count": null},
    "summary":   {"file": "summary.md",     "path": "...", "status": "present", "count": null}
  },
  "sources":       [{"source_id": "S1", "title": "...", "reading_status": "read"}],
  "uncertainty":   [{"type": "pending|evidence_error|check_error", "item": "...", "reason": "...", "detail": "..."}],
  "pending_human": [{"item": "...", "reason": "...", "next_action": "..."}],
  "change_log":    [{"ts": "2026-12-01T00:00:00Z", "step": "init|merge", "note": "..."}],
  "errors": [], "degradations": [],
  "runtime": {"started_at": "...", "finished_at": "..."}
}
```

- `outputs` 七个键镜像 output_contract；`init` 时全部 `status=missing`，成稿后更新。
- `status=complete` 当且仅当：七产物齐备、evidence/check 均 ok、errors 为空。
- `sources` 为 sources.json 的条目摘要（source_id/title/reading_status），不复制全文。
- 坏/空输入时 `init` 自动写最小合法产物并置 `insufficient_evidence`/`input_error`。

## 3. terms.json / pending.json（术语与待补证）

```json
{
  "version": "1.0.0",
  "domain": "多孔材料的气体吸附与孔结构表征",
  "terms": [{
    "id": "T001",
    "zh": "比表面积",
    "en": "specific surface area",
    "subfield": "孔结构表征",
    "definition_zh": "单位质量物质的总表面积，常用 BET 法测定。",
    "definition_en": "optional",
    "usage_boundary": "仅指经物理吸附测得的表面积，区别于几何比表面积。",
    "aliases": ["BET 比表面积", "SSA"],
    "evidence_ids": ["E001", "E002"],
    "status": "collected",
    "review_status": "to_verify",
    "notes": ""
  }]
}
```

- `id` 全程稳定；C03 保留旧表 ID，合并时在新表记 `merged_from`/去向（写入 changes.json）。
- 每个 `evidence_ids` 必须能在 evidence.json 找到；pending/deprecated 状态可暂缺证据，但必须进 pending.json。
- 正式表 `status=collected` 的条目必须同时给 `review_status`。

```json
{ "pending": [{
  "id": "P001",
  "zh": "待核术语",
  "en": "candidate term",
  "reason": "concept_mismatch",
  "detail": "中文与英文所指概念不一致的具体说明。",
  "related_term_ids": ["T001"],
  "next_action": "补充该英文在原文中的定义句后再判定。"
}]}
```

## 4. sources.json / evidence.json（来源与逐字证据）

```json
{ "sources": [{
  "id": "S001",
  "type": "journal_article",
  "title": "...",
  "authors": ["..."],
  "year": 2020,
  "journal": "...", "volume": "...", "issue": "...", "pages": "...",
  "doi": "10.xxxx/xxxxx",
  "language": "zh",
  "reading_scope": "source_card|abstract|full_text|metadata_only",
  "status": "read",
  "file": "source-cards/S001.md",
  "sha256": "optional",
  "license": "optional"
}]}
```

```json
{ "evidence": [{
  "id": "E001",
  "source_id": "S001",
  "locator": "第 3 页 / §2.1 / 表格 1",
  "quote": "材料中的逐字短引文。",
  "quote_lang": "zh",
  "term_ids": ["T001"],
  "reading_status": "read",
  "notes": "情境说明，不与引文混淆。"
}]}
```

- `quote` 必须是材料原文字串；解析失败标 `[无法解析]` 并进 pending，不得改写或补造。
- `locator` 用材料内可定位的位置（页/节/表/图）；来源卡与 sources.json 同属一份材料，不得重复计数。
- DOI/卷期取不到写 `unknown`；只有给定元数据时只按元数据引用。

## 5. changes.json / run-log.json（维护留痕）

```json
{ "changes": [{
  "id": "C001",
  "type": "merge|revise|add|deprecate|status_change|dedup",
  "term_ids": ["T001", "T002"],
  "before": {"zh": "旧值", "evidence_ids": []},
  "after":  {"zh": "新值", "evidence_ids": ["E001"], "merged_from": ["T002"]},
  "reason": "两词形同指一概念，合并并保留稳定 ID。",
  "evidence_ids": ["E001"],
  "timestamp": "2026-12-01T00:00:00Z"
}]}
```

```json
{ "run_log": {
  "case_id": "C01",
  "started_at": "...", "finished_at": "...",
  "tool": "deepseek-harness + bilingual-terminology skill",
  "execution_conditions": {"network": "offline", "budget_seconds": 900, "max_requests": 64},
  "steps": [{"step": "init", "note": "...", "ts": "..."}],
  "unfinished": ["未完成项说明"],
  "degradations": []
}}
```

## 6. 评分维度 → 清单映射

| 评分项 | 分值 | 抓手（对应 SKILL.md §5 自检清单） |
|---|---|---|
| R01 任务完成度 | 15 | 七产物齐备；三案例业务结构保留 |
| R02 结果正确性 | 15 | 中英对应经证据核对；无 concept_mismatch 混入正式表 |
| R03 结果完整性 | 5 | 定义/边界/别名/状态字段齐全 |
| R04 结果可核验性 | 5 | locator+逐字 quote 三向闭合，脚本 evidence 通过 |
| R05 质量增益 | 15 | 同材料下条目可回查、无裸术语、无编造 |
| R06 效率增益 | 5 | 骨架先行 + 自动校验减少返工 |
| R07 增益可验证性 | 5 | run-log/changes 留痕，可复跑对照 |
| R08 新增能力 | 5 | 证据三向闭合 + concept_mismatch 识别 |
| R09 方法改进 | 5 | 重复词形归并留痕、先落骨架再增量 |
| R10 创新证据 | 5 | changes.json before/after + 待补证 reason |
| R11 调用易用性 | 3 | 相对路径子命令，--help 可读 |
| R12 运行稳定性 | 4 | 空输入/坏 JSON/超限材料容错 |
| R13 异常处理 | 3 | 缺软件/缺数据如实标注，不崩溃 |
| R14 文档完整性 | 3 | SKILL.md + conventions + 脚本齐备 |
| R15 资源可复用性 | 4 | 纯标准库、确定性、换领域可用 |
| R16 分享推广价值 | 3 | 说明适用范围与公开任务结构 |

## 7. 降级规则（缺什么标什么，绝不编造）

| 情况 | 处置 |
|---|---|
| 材料缺失 / 读取失败 | 状态标 `missing`/`access_failed`，条目进 pending 写 reason，不按文件名补内容 |
| 文献无全文 | 仅用给定元数据，缺失字段写 `unknown`，禁止杜撰 DOI/卷期 |
| 中英概念不对应 | 记 `concept_mismatch`，进 pending，不进正式表 |
| 两来源冲突 | 并列各方 + 来源，标 `[冲突待确认]`；需取舍时声明依据 |
| 关键词出现 | 不能单独构成定义，须有定义句或情境支撑 |
| 材料超 2MB | 脚本跳过并记录 degradations，说明未处理部分 |
| 脚本运行失败 | 保留骨架，手工补字段，失败原因写 errors |
| 网络不可用 | 不声称联网检索，只基于离线材料产出 |

## 8. 提交前自检

```bash
python3 -B scripts/main.py --help        # 退出码 0
python3 -B scripts/main.py selfcheck     # 空输入/坏 JSON/全流程三路通过
python3 -B scripts/selftest.py           # 等价自检，退出码 0
```
