# 规范：schema 与标记约定（Conventions）

本文件定义本 Skill 的四个核心数据结构的字段与标记语法。所有 JSON 用 UTF-8 写入，
脚本用 `json.load` 可读；`claim_id`/`ref_id` 是**裸标识符**（不含 `S:`/`C:` 前缀）。

## 1. result.json（最终产物）

顶层键 = `case_id` + case.json `output_contract` 全部字段 + 固定附加字段。

```json
{
  "case_id": "来自 /input/case.json 的 id/case_id",
  "<output_contract 字段>": "原样回填；缺值 null/[]/{}",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "sources": [
    {"claim_id": "1", "locator": "notes.md#L12", "quote": "逐字原文",
     "source_file": "notes.md", "kind": "number|unit|sample_size|figure|caption|conclusion|citation",
     "ref_ids": ["smith2020"]}
  ],
  "uncertainty": [
    {"type": "unresolved_marker|material_gap|source_conflict", "marker": "待确认", "note": "..."}
  ],
  "pending_human": ["需人工确认项"],
  "change_log": [{"ts": "ISO", "step": "init|evidence|draft|verify|close", "note": "..."}],
  "errors": [], "degradations": [], "runtime": {"started_at": "...", "elapsed_seconds": 0, "phase": "skeleton"}
}
```

- `status` 是“最大有效前缀”：`complete` 仅在 merge 判定 deliverable 已产出、无悬空 `[S:]`/`[C:]`、
  无缺 trace、无材料缺口时成立；否则 `partial`。
- output_contract 字段未定义时，默认 `deliverable`、`fact_source_map`、`version_limits`。

## 2. material_index.json（证据库，写 /app/work/）

```json
{
  "materials": [{"file": "相对路径", "type": "text|document|image|contract|other", "size": 1234, "status": "pending|skipped_oversize"}],
  "claims": [
    {"claim_id": "1", "text": "该断言的可读摘要", "locator": "材料文件#页码/行号",
     "quote": "材料中的逐字原文（必须）", "source_file": "材料相对路径",
     "kind": "number|unit|sample_size|figure|caption|conclusion|citation",
     "ref_ids": ["支撑该断言的 ref_id"], "status": "ok|unverified|conflict"}
  ],
  "citations": [
    {"ref_id": "smith2020", "authors": "...", "year": "2020", "title": "...",
     "journal": "...", "volume": null, "issue": null, "pages": null, "doi": "unknown",
     "status": "ok|unknown|missing"}
  ],
  "conflicts": [{"a": "...", "b": "...", "locators": ["..."], "note": "..."}],
  "gaps": ["缺失的材料/字段说明"]
}
```

规则：

- `quote` 必须是材料原文字串；取不到写 `[无法解析]`，并把 claim 的 `status` 标为 `unverified`。
- `locator` 用可定位表达：`文件名#L12`（行号）、`文件名#第3页`、`文件名#表2` 均可。
- 冲突不隐藏：同一指标两个来源不一致时，两个都进 `claims`，并在 `conflicts` 记录，正文标 `[冲突待确认]`。

## 3. 稿件标记语法（manuscript.md）

| 标记 | 含义 | 例子 |
|-|-|-|
| `[S:claim_id]` | 该句事实来自 material_index 的 claim | `剂量为 42 mg/kg [S:1]。` |
| `[C:ref_id]` | 该句论断由该文献支撑 | `该方法已广泛采用 [C:smith2020]。` |
| `[待确认]` `[缺失]` `[冲突待确认]` `[无法解析]` `[待核]` | 缺项/待办显式标注 | `图注 [缺失]。` |

文末参考文献区格式：

```text
## 参考文献
[C:smith2020] Smith J, et al. Title. Nature 2020;580(7805):120-125. DOI:10.1038/xxxx.
```

校验器（`main.py evidence`）检查：每个 `[S:]` 在 claims 中有定义且带 locator+quote；
每个 `[C:]` 在 citations 或参考文献区有定义；索引中已定义未使用的引用会被列为
`unused_citations`。

## 4. budget_ledger.json（时间预算台账，写 /app/work/）

```json
{
  "created_at": "ISO", "start_epoch": 1733280000.0, "deadline_epoch": 1733280900.0,
  "total_seconds": 900, "request_budget": 64, "requests_used": 0,
  "phases": [{"id": "skeleton", "window": [0, 180], "requests": [3, 8], "goal": "...", "exit": "..."}],
  "checkpoints": [{"ts": "ISO", "step": "evidence", "note": "...", "elapsed_seconds": 123.4, "phase": "evidence", "requests_used": 12}]
}
```

- `checkpoint` 由 Agent 在每阶段结束时调用，把请求用量（Agent 侧计数）写入台账，
  并把 ts/step/note 追加到 result.json 的 change_log。
- `budget` 报告 elapsed/remaining/phase/requests 与告警（超 900 秒、请求用满 64 次、
  进入余量阶段）。

## 5. 可编辑性与预览

- 文本类主产物给 `.md`，保留章节层级、图注编号、引用格式，可直接在 Word/Markdown 继续编辑。
- 要求 docx/xlsx/pptx 时，除生成 Office 文件外，另渲染真实 PDF/PNG 预览放 `/app/output/`，
  便于复核者直接查看。

## 6. 最小调用示例（示意输出，非正式案例结果）

输入目录示例：

```text
/input/case.json        # {"id":"case-demo","output_contract":{"deliverable":{...},"fact_source_map":{...},"version_limits":{...}}}
/input/task.md          # 题目与运行约定
/input/notes.md         # 事实底稿 / 实验记录
/input/refs.bib         # 参考文献（可选）
```

调用与示意输出：

```bash
python3 scripts/main.py init --input /input --output /app/output --work /app/work
# → {"case_id":"case-demo","status":"partial","output_contract_fields":["deliverable","fact_source_map","version_limits"],...}

python3 scripts/main.py plan --work /app/work
# → 打印 900s/64 请求的阶段预算表（skeleton/evidence/draft/verify/close/reserve）

python3 scripts/main.py evidence --draft /app/output/manuscript.md --index /app/work/material_index.json --work /app/work
# → {"dangling_s":[],"dangling_c":[],"untraced_claims":[],"ok":true}

python3 scripts/main.py merge --result /app/output/result.json --work /app/work
# → {"status":"complete","source_count":12,"uncertainty_count":2}
```

示意 `result.json`（截断，非正式案例结果）：

```json
{
  "case_id": "case-demo",
  "deliverable": {"path": "manuscript.md", "files": ["manuscript.md"], "description": "六章节稿件", "format": "markdown"},
  "fact_source_map": [],
  "version_limits": {"modifications": [], "pending_human": [], "material_gaps": [], "anomalies": []},
  "status": "partial",
  "sources": [],
  "uncertainty": [],
  "pending_human": [],
  "change_log": [{"ts": "2026-12-04T00:00:00+0000", "step": "init", "note": "骨架落盘；正文尚未产出"}]
}
```

