# 规范与 Schema（Conventions）

本文件定义学术论文写作 Skill 的文件契约、字段 schema 与标记语法。脚本只做结构校验，
科研内容由 Agent 依据材料抽取；两者以本 schema 对接。

## 1. 目录与文件

```text
/app/input/                 # 运行时只读输入（case.json、task.md、材料）
/app/work/                  # 中间产物
/app/work/material_index.json
/app/work/contract_meta.json
/app/work/evidence_report.json
/app/work/check_report.json
/app/output/                # 最终产物
/app/output/result.json
/app/output/manuscript.md   # 主稿件（可编辑 Markdown）
```

## 2. 输入发现规则

- 扫描 `/input/`（含子目录），不假设固定文件名；`.pdf/.docx/.pptx/.xlsx/.png/...` 记为 binary，
  `.md/.txt/.csv/.json/...` 记为 text，其余 unknown。
- 单文件 > 2MB 跳过并记入 `degradations`。
- `case.json` 优先；否则取含 `id`/`case_id`/`output_contract` 的顶层 JSON。
- `output_contract` 支持三种形态，统一归一化为「字段名 → 默认值」字典：
  - 字符串：单字段；
  - 列表：元素为字符串或 `{"name": ...}`；
  - 字典：取全部键。
  缺省时为 `deliverable`、`fact_source_map`、`version_limits`。缺值给 `null`（列表类字段给 `[]`）。

## 3. result.json schema

```json
{
  "case_id": "字符串，来自 case.json 的 id/case_id，缺省文件名",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "<output_contract 每个字段>": "null 或 []，Agent 收口时回填",
  "sources": [{"type": "claim|citation", "claim_id|ref_id": "...", "locator": "...", "quote": "...",
               "authors": "...", "year": "...", "journal": "...", "doi": "..."}],
  "uncertainty": [{"marker": "...", "note": "...", "ts": "..."}],
  "pending_human": ["需人工确认项"],
  "change_log": [{"ts": "...", "step": "init|evidence|check|merge|...", "note": "..."}],
  "errors": [], "degradations": [],
  "runtime": {"budget_seconds": 900, "budget_requests": 64, "max_tokens_per_response": 16384,
              "started_at": "...", "steps": []},
  "score_alignment": {"actual_effect": {"points": 40, "sub": [...], "steps": [...], "checks": [...], "artifacts": [...]},
                      "use_gain": {...}, "innovation_gain": {...}, "reliability": {...}, "ecosystem": {...}}
}
```

`status` 语义与判定：

| status | 条件 |
|-|-|
| `insufficient_evidence` | 无材料且无有效 case.json |
| `input_error` | case.json 缺失或不可解析（但有材料/文件） |
| `partial` | 有可编辑产物但存在悬空标记、缺 trace、缺口或待核项 |
| `complete` | deliverable 已产出且 evidence/check 均 ok、无 gaps |
| `failed` | 运行时不可恢复失败（由 Agent 手工置位） |

## 4. material_index.json schema

```json
{
  "case_id": "...",
  "input_dir": "/input",
  "materials": [{"name": "...", "path": "...", "rel": "...", "kind": "text|binary|unknown",
                 "size": 123, "sha256": "前16位"}],
  "claims": [{"claim_id": "m1", "locator": "materials/a.md#p2", "quote": "材料原文字串",
              "kind": "number|unit|sample_size|figure_caption|conclusion|...", "note": ""}],
  "citations": [{"key": "r1", "authors": "...", "year": "...", "journal": "...",
                 "volume": "...", "issue": "...", "pages": "...", "doi": "...", "title": "..."}],
  "conflicts": [{"a": "claim/来源", "b": "claim/来源", "note": "冲突描述"}],
  "gaps": [{"item": "缺什么", "note": "原因"}],
  "degradations": []
}
```

字段要求：

- 每条 claim 必须含 `claim_id`、`locator`、`quote`；`quote` 是材料**逐字原文**，取不到写
  `[无法解析]`；`locator` 形如 `文件名#页/段`。
- 每条 citation 必须含 `key`；作者/年份/期刊/卷期/页/DOI 按给定文献填，缺失写 `unknown`，
  **禁止杜撰 DOI**。
- `conflicts` 记录口径不一致（并列双方 + 来源）；`gaps` 记录缺失（缺图注、缺文献全文等）。

## 5. 正文标记语法

- 事实来源：`[S:claim_id]`，紧跟被断言句；claim_id 必须能在 material_index.claims 中找到。
- 引用标记：`[C:key]`，紧跟被支撑句；key 必须在文末参考文献区有定义行。
- 参考文献定义行：行首 `[C:key]` 后接 `作者. 题目. 期刊 年份;卷(期):页. DOI` 最小可核格式。
- 缺项/待核标记：`[缺失]`、`[待确认]`、`[冲突待确认]`、`[无法解析]`、`[待核]`，脚本会汇总
  到 `uncertainty`。

## 6. score_alignment 字段

由 `SCORING_DIMENSIONS` 常量在 `init` 时写入，把题面评分维度映射到步骤、清单与产物：

```json
{"actual_effect": {"points": 40, "sub": [["task_completion", 15], ...],
  "goal": "...", "steps": ["Step1", "Step2", "Step3"],
  "checks": ["A 输出契约", "B 事实一致", "D 章节完整"], "artifacts": ["manuscript.md", ...]}}
```

复核者可据此定位：某维度是否被落实 → 看对应 artifacts 是否真实产出 → 看对应 report 是否通过。
