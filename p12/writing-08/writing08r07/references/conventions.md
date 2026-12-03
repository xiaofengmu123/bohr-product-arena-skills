# 数据结构约定（Conventions）

本文定义本 Skill 的全部产物 schema 与引用规则。所有 JSON 均为 UTF-8、2 空格缩进、可被
`json.load` 解析；`case_id` 在七个产物与 `result.json` 中保持一致。

## 1. 标识符规则

- 术语 `term_id`：`T` + 4 位数字，如 `T0001`；合并后原 ID 保留（status=`merged_into`），
  不回收、不复用。
- 证据 `evidence_id`：`E` + 4 位数字，如 `E0001`。
- 来源 `source_id`：`S` + 4 位数字，如 `S0001`。
- 变更 `change_id`：`C` + 4 位数字，如 `C0001`。
- 待补证 `pending_id`：`P` + 4 位数字，如 `P0001`。

稳定 ID 一经发布即固定；C03 维护时只增加 `changes.json` 记录，不删除旧 ID，只以
`merged_into` / `removed` 标注去向。

## 2. terms.json

```json
{
  "case_id": "…",
  "domain": "…",
  "terms": [
    {
      "id": "T0001",
      "zh": "比表面积",
      "en": "specific surface area",
      "subfield": "孔结构表征",
      "definition": "单位质量材料的总表面积",
      "usage_boundary": "多孔材料表征；区别于外表面积",
      "aliases": {"zh": ["比表面"], "en": ["SSA", "BET surface area"]},
      "evidence_ids": ["E0001"],
      "status": "collected",
      "review_status": "accepted",
      "origin": "new",
      "notes": ""
    }
  ]
}
```

字段约定：

| 字段 | 必填 | 说明 |
|-|-|-|
| `id` | 是 | 稳定 ID，唯一 |
| `zh` / `en` | 是 | 规范中文名与英文名 |
| `subfield` | 是 | 子方向/语境 |
| `definition` | 是 | 简要定义，须有证据支撑 |
| `usage_boundary` | 是 | 使用边界（适用范围/易混概念区分） |
| `aliases` | 否 | 别名（中英均可），有则录、无则 `{}` |
| `evidence_ids` | 是 | 至少一条已收录证据；`merged_into`/`removed` 可空 |
| `status` | 是 | `collected` / `revised` / `merged_into` / `removed` / `pending` |
| `review_status` | 否 | 评审状态与收录状态分开记录 |
| `origin` | 否 | `new` / `existing` / `merged`（区分已有、补证、新增） |
| `merged_into` | 条件 | status=`merged_into` 时必填，指向存活 term_id |

规则：证据不足、冲突或无法确认的条目**不得**放 terms.json，应进 `pending.json`。

## 3. pending.json

```json
{
  "case_id": "…",
  "pending": [
    {
      "id": "P0001",
      "zh": "孔径",
      "en": "pore size",
      "reason": "材料中两个来源对孔径口径不一致，且均无权威定义",
      "related_term_ids": ["T0003"],
      "evidence_ids": ["E0002"],
      "source_id": "S0001"
    }
  ]
}
```

`reason` 必填且具体（缺证据 / 证据冲突 / 无原文 / 概念不对应 / 访问失败等），不得写空串。

## 4. sources.json

```json
{
  "case_id": "…",
  "sources": [
    {
      "source_id": "S0001",
      "kind": "paper",
      "title": "…",
      "authors": "…",
      "year": 2024,
      "venue": "…",
      "doi": null,
      "url": null,
      "file": "source-cards/src01.md",
      "reading_status": "read",
      "actual_reading_scope": "摘要与方法段",
      "sha256": "…",
      "version": "…"
    }
  ]
}
```

`reading_status` 取值与含义：

| 值 | 含义 |
|-|-|
| `read` | 已实际读取（至少声明范围） |
| `unread` | 已有但尚未读取 |
| `missing` | 题面/清单提及但未提供 |
| `access_failed` | 提供但访问/解析失败 |
| `concept_mismatch` | 概念与本条目确实不对应 |

来源卡（source-cards/）与 sources.json 是同一材料的阅读版与结构化版，**不重复计数**；
若两者都存在，二者需指向同一 `source_id`。

## 5. evidence.json

```json
{
  "case_id": "…",
  "evidence": [
    {
      "evidence_id": "E0001",
      "source_id": "S0001",
      "term_ids": ["T0001"],
      "quote": "比表面积（specific surface area）",
      "locator": "source-cards/src01.md:3",
      "context_summary": "该处给出比表面积的中英文对应",
      "reading_scope": "src01.md 第 1–5 行"
    }
  ]
}
```

- `quote` 必须是来源材料的**逐字原文字串**；取不到标 `[无法解析]`，不凭记忆补写。
- `locator` 必须具体（文件 + 行/段/页）；`term_ids` 关联被支撑的术语。
- `source_id` 必须能在 sources.json 找到；`term_ids` 必须能在 terms.json 找到。

## 6. changes.json

```json
{
  "case_id": "…",
  "changes": [
    {
      "change_id": "C0001",
      "term_id": "T0001",
      "change_type": "merge",
      "before": {"zh": "比表面", "en": "surface area"},
      "after": {"zh": "比表面积", "en": "specific surface area"},
      "reason": "统一为更规范的表达，原文使用 specific surface area",
      "evidence_ids": ["E0001"],
      "merged_into": "T0002",
      "ts": "2026-12-04T00:00:00Z"
    }
  ]
}
```

`change_type` ∈ `add` / `merge` / `replace` / `verify` / `expand` / `correct` / `remove`。
`merge`/`replace`/`correct` 必填 `before` 与 `after`；`merge` 还需 `merged_into`。保留原始输出
与人工修订：若人工改过，另存原始文件（如 `terms.raw.json`）并在此记录。

## 7. run-log.json

```json
{
  "case_id": "…",
  "started_at": "…",
  "ended_at": null,
  "budget": {"seconds": 900, "requests": 64, "max_tokens": 16384},
  "steps": [{"step": "init", "ts": "…", "note": "…"}],
  "tools_used": [],
  "unfinished": []
}
```

记录实际执行条件与未完成部分；复跑验证流程与证据，不要求随机文字逐字相同。

## 8. result.json（收口文件）

```json
{
  "case_id": "…",
  "deliverables": ["terms.json", "…"],
  "fact_source_map": "evidence.json",
  "version_limits": "changes.json",
  "status": "complete",
  "sources": [],
  "uncertainty": [],
  "pending_human": [],
  "change_log": [],
  "errors": [],
  "degradations": [],
  "runtime": {}
}
```

- 顶层 = `case_id` + output_contract 全部键 + 固定附加字段；未知键不改名、不删除。
- `status` 取值见 SKILL.md 第 3 节；`deliverables` 由 `merge` 以实际产物回填。
- `uncertainty` 覆盖全部 `[待确认]`/`[缺失]`/`[冲突待确认]`/`[无法解析]` 标记；
  `pending_human` 列出需人工决策项；`change_log` 保留从骨架到成稿的每次改动。

## 9. 领域模板（参考领域，非预写术语）

本包内置参考领域「多孔材料的气体吸附与孔结构表征」，但领域由 `/input/case.json` 的
`domain`/`subfield` 声明驱动，换领域时无需改脚本。建表时按下列字段格规范落术语，内容
一律从给定材料取证：

- 子方向（subfield）候选：`气体吸附`、`孔结构表征`、`比表面积`、`孔径分布`、`吸附等温线`、
  `回滞环`、`微孔/介孔/大孔`、`孔容`、`吸附量/吸附剂` 等；以材料实际出现为准。
- 定义字段：优先采用材料中的定义句或可推出的口径；两个来源口径不一致时并列并标
  `[冲突待确认]`，不自行仲裁。
- 使用边界字段：写明适用条件与易混概念（如 `比表面积` 与 `外表面积`、`微孔` 与 `介孔` 的
  孔径分界；分界数值必须有来源，不得凭常识填）。
- 别名字段：同一概念的中英文同义/缩写（如 `SSA`/`BET surface area`）仅在材料出现或
  可严格等价时收录，并在 evidence 中留对应 quote。
- 数量目标：参考任务建表 6 条、维护可至 7 条；未达目标时在 summary.md 如实说明缺口，
  绝不虚构条目凑数。

## 10. 三案例业务结构（C01–C03）

| 案例 | 输入 | 关键动作 | 关键产物 |
|-|-|-|-|
| C01 审计旧表 | existing-library.json、existing-evidence.json、sources.json、provenance.json、source-cards/ | 逐条核对中英对应、归并重复表达、标注缺来源笔记 | terms.json + pending.json + 逐项问题与修订依据 |
| C02 建新表 | brief.json、sources.json、source-cards/ | 从原始语境定规范表达、概念边界与证据关联 | terms.json + evidence.json + 实际完成范围 |
| C03 维护旧表 | 旧表、原证据、change-requests.json、来源索引、来源卡 | 保留稳定 ID 与原始版本，有记录地补证/修订/扩充 | 新版本 + pending.json + changes.json（合并去向、前后值） |

三案例均离线运行（无网络），不能声称完成联网检索；同一论文不同入口视为同一来源，
以 source_id 归并，不重复计数。

## 11. 工作区中间文件（/app/work/）

`init` 会在工作区落盘以下中间文件，供后续 evidence/check/merge 复用：

- `material_index.json`：`{case_id, input_dir, case_file, task_file, generated_at, files[], degradations[]}`
  `files[]` 每条含 `path/relpath/name/ext/size/sha256/skipped/error`；`degradations[]` 记录
  `missing_input_dir`、`oversize_skipped`、`too_many_files`、`stat_failed` 等降级事件。
  Step 1 应在其中追加 `claims[]`（候选术语证据，每条含 `source_id` + 逐字 `quote` + `locator`）、
  `conflicts[]`、`gaps[]`。
- `contract_meta.json`：`{case_id, output_contract, defaults_used, case_json_error}`，记录
  契约来源与是否使用了默认值。
- `evidence_report.json` / `check_report.json`：由 `evidence` / `check` 子命令写入，供 `merge`
  读取并合并回 result.json。

这些文件是过程产物，不计入七类交付物；评审复核时可打开以还原每一步的发现与校验结果。
