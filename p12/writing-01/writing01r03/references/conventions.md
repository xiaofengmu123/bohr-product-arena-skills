# 约定与 schema（Conventions & Schema）

本文定义本 Skill 的输入/输出契约、证据标记与材料索引 schema。字段名与值均为
确定性约定：脚本只做校验与合并，不生成科研内容。

## 1. 输入契约

运行时真实输入位于 `/input/`：

- `/input/case.json`：任务说明、`id`/`case_id`、`output_contract` 与材料/约束。
- `/input/task.md`：题目与评分/运行约定（可缺省）。
- 科研材料：可能在 `/input/` 或 `/input/materials/` 等子目录，格式含 PDF、
  DOCX、XLSX、CSV、图片、Markdown 等。

规则：

1. **先发现，再假设**：递归扫描输入目录，不假设固定文件名；超过 2MB 的单文件
   跳过并在 manifest 记录 `skip: oversize>2MB`。
2. **output_contract 原样回填**：以 case.json 的 `output_contract` 为准，全部键
   写入 result.json 顶层，不改名、不删未知键；未定义时默认
   `deliverable` / `fact_source_map` / `version_limits`。
3. **编码容错**：按 `utf-8-sig → utf-8 → latin-1` 降级解码；坏 JSON 记录
   `input_error`，不崩溃。
4. **不凭文件名/领域标签补造数据**：PDF/图片/DOCX 由 Agent 用 pdftotext、
   渲染、OCR 真实解析后，以 `records.jsonl` 提交结构化证据。

## 2. 输出契约（result.json）

必须产出 `/app/output/result.json`，顶层键 = `case_id` + output_contract 全部
字段 + 固定附加字段。

```json
{
  "case_id": "来自 /input/case.json 的 id/case_id",
  "<contract key>": "原样回填；已知字段回填真实产物路径",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "schema_version": "1.0.0",
  "sources": {"claims": [], "citations": []},
  "uncertainty": [],
  "pending_human": [],
  "change_log": [{"seq": 1, "step": "init", "ts": "逻辑时钟", "note": ""}],
  "errors": [],
  "degradations": [],
  "runtime": {"clock": "logical", "steps": 5}
}
```

- `status` 与实际完成度一致：有缺项用 `partial`；材料不足 `insufficient_evidence`；
  输入损坏 `input_error`；脚本异常 `failed`；无悬空、无缺 trace、无缺口且
  主产物已产出才可 `complete`。
- `change_log`：每次改动 `seq`/`step`/`ts`/`note` 留痕。`ts` 为**逻辑时钟**
  （固定纪元 + step 秒），不含墙钟时间，因此同输入重跑逐字节一致。
- `runtime` 同样不含墙钟，用于可复现性审计。

## 3. 材料索引（/app/work/material_index.json）

```json
{
  "schema_version": "1.0.0",
  "case_id": "",
  "input_manifest": [{"path": "", "size_bytes": 0, "sha256": "", "kind": ""}],
  "output_contract": {},
  "materials": [{"file": "", "kind": "", "sha256": "", "locator_base": "", "parse_status": ""}],
  "claims": [],
  "citations": [],
  "conflicts": [],
  "gaps": []
}
```

### claim（事实断言，每条必须可回溯）

| 字段 | 含义 |
|-|-|
| `claim_id` | 正文 `[S:claim_id]` 的唯一键 |
| `text` | 规范化后的断言（短句） |
| `quote` | 材料**逐字原文**，取不到写 `[无法解析]` |
| `locator` | 材料位置，如 `materials/paper.md#L3` 或 `materials/a.pdf#p4` |
| `source_file` | 来源文件相对路径 |
| `kind` | `numeric`/`conclusion`/`figure_caption`/`term`/`fact` |
| `supporting_refs` | 支撑该断言的 `[C:key]` 列表 |

### citation（文献条目）

| 字段 | 含义 |
|-|-|
| `key` | 正文 `[C:key]` 的唯一键 |
| `authors`/`year`/`title`/`venue`/`volume`/`issue`/`pages` | 文献元数据 |
| `doi` | 缺失写 `unknown`，禁止杜撰 |
| `locator`/`quote` | 文献条目的来源位置与逐字原文 |

### conflict / gap

- `conflict`：两来源口径冲突，并列双方与 `resolution`，正文标 `[冲突待确认]`。
- `gap`：材料缺失项，正文标 `[缺失]`，不硬填。

## 4. 稿件标记（manuscript.md）

- `[S:claim_id]`：事实溯源，紧跟数值/单位/样本量/图注/关键结论。
- `[C:key]`：引用绑定，紧跟其支撑的论断。
- 待核标记：`[待确认]` `[缺失]` `[冲突待确认]` `[无法解析]` `[待核]`。
- 文末参考文献区每条以 `[C:key]` 开头定义，格式：
  `[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI`（缺项写 `unknown`）。

## 5. records.jsonl（Agent → 脚本的证据通道）

每行一条 JSON，`type` 为 `claim` / `citation` / `conflict` / `gap`。脚本校验
必填字段后合并进索引；同 `claim_id`/`key`/`id` 首见即留，重复行记录警告。

```json
{"type":"claim","claim_id":"S1","text":"...","quote":"...","locator":"...","source_file":"...","kind":"numeric","supporting_refs":["C1"]}
{"type":"citation","key":"C1","authors":"...","year":2020,"title":"...","venue":"...","doi":"unknown","locator":"...","quote":"..."}
{"type":"conflict","id":"X1","description":"...","parties":["..."],"resolution":""}
{"type":"gap","id":"G1","description":"...","scope":"...","impact":""}
```

## 6. 确定性保证

- 所有 JSON 用 `sort_keys=True` + 固定缩进写出，键序稳定。
- 列表按 `claim_id`/`key`/`id` 的自然排序（大小写不敏感、数字按数值）。
- `ts`/`runtime` 用逻辑时钟，不引入墙钟时间。
- `change_log` 由 init→record→evidence→check→merge 固定顺序重建。

因此：**同一输入（材料 + records.jsonl + 稿件）下，脚本产出的 result.json、
fact_source_map.json、version_limits.md 与各报告逐字节一致**。稿件正文由 Agent
按本约定生成；脚本保证校验与合并环节可复现。
