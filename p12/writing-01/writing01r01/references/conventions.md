# 约定与 Schema（Conventions）

本文定义 Skill 的输入输出契约、证据映射结构与校验规则。脚本按此实现，Agent 按此填写。

## 1. result.json 顶层结构

```json
{
  "case_id": "来自 case.json 的 id/case_id，缺省用文件名",
  "<output_contract 字段>": "原样回填全部键，缺值 null/[]，不改名不删未知键",
  "status": "complete | partial | insufficient_evidence | input_error | failed",
  "sources": [],
  "uncertainty": [],
  "pending_human": [],
  "change_log": [{"ts": "...", "step": "...", "note": "..."}],
  "errors": [],
  "degradations": [],
  "runtime": {"started_ts": "...", "finished_ts": "...", "schema_version": "..."}
}
```

- `status` 必须诚实：有缺项、缺 trace、quote 未命中或结构问题用 `partial`；材料不足用
  `insufficient_evidence`；坏 JSON 用 `input_error`；脚本级失败用 `failed`。不得虚标 `complete`。
- output_contract 未定义时默认字段为 `deliverable`、`fact_source_map`、`version_limits`。
- `sources` 由 `merge` 自动回填：claim 条目含 `claim_id/kind/locator/quote/quote_verification/status`，
  文献条目含 `ref_id/author/year/journal/volume/pages/doi/supporting_statements`。

## 2. material_index.json（证据映射，本包核心）

```json
{
  "schema_version": "1.0.0",
  "case_id": "...",
  "materials": [
    {
      "material_id": "M01",
      "src_path": "materials/paper.pdf",
      "ext": ".pdf",
      "size": 123456,
      "parse_status": "pending | ok | partial | failed",
      "parse_note": "",
      "extracted_path": "extracted/M01.txt",
      "locator_scheme": "page | para | row",
      "is_material": true,
      "skipped": false
    }
  ],
  "claims": [
    {
      "claim_id": "C1",
      "kind": "numeric | unit | sample_size | statistic | figure_caption | table_caption | citation | term | method | conclusion | other",
      "statement": "该 claim 的人读断言（可含数字/单位）",
      "locator": {"material_id": "M01", "location": "p3 ¶2", "offset": 1234, "length": 56},
      "quote": "材料中的逐字原文片段",
      "quote_status": "verbatim | paraphrase | unresolved",
      "confidence": "high | medium | low",
      "status": "confirmed | conflict | missing | pending",
      "used_by": ["S1"]
    }
  ],
  "statements": [
    {"statement_id": "S1", "text": "稿件中的论断句", "claims": ["C1"], "section": "results"}
  ],
  "citations": [
    {
      "ref_key": "ref1",
      "author": "...", "year": "...", "journal": "...", "volume": "...",
      "pages": "...", "doi": "...",
      "supporting_statements": ["S1"],
      "status": "used | defined_unused | missing"
    }
  ],
  "conflicts": [],
  "gaps": [],
  "pending_human": []
}
```

### 2.1 双向映射规则

- 稿件中的 `[S:statement_id]` 必须能在 `statements` 中找到（正向）；每条 statement 至少引用一个
  claim；每条 claim 的 `used_by` 必须反指回引用它的 statement（反向）。`evidence` 校验两个方向。
- 稿件中的 `[C:key]` 必须能在 `citations` 中找到；每条 citation 的 `supporting_statements` 必须
  列出它支撑的 statement（引用-论断绑定），为空视为“装饰性引用/定义未使用”。

### 2.2 quote 逐字核对

- `quote` 必须是材料原文字串，不得改写、补全或翻译后冒充原文。取不到标 `[无法解析]`，`quote_status`
  写 `unresolved`。
- `evidence` 把 quote 与 `extracted/<material_id>.txt`（归一化空白后）做子串比对，产出
  `quote_verification`：`confirmed`（逐字命中）/ `confirmed_fuzzy`（忽略大小写命中）/
  `not_found`（未命中，致命）/ `unverified`（抽取文本缺失）/ `too_short`（归一化后 <8 字符）。
- 只有 `confirmed` 或 `confirmed_fuzzy` 才算“逐字 quote 核对通过”；`not_found` 阻止 `complete`。

### 2.3 locator 方案

- `page`：PDF/Office/图片类，用 `p3`（页）可加段落 `p3 ¶2`；`para`：文本类，用 `¶3` 或
  `第3段`；`row`：表格类，用 `row 12` 或 `sheet1!C12`；数据区间用 `p3-p4`。
- `location` 由抽取者给出；脚本只校验非空与 `material_id` 存在，具体页码/段落由人工或抽取工具保证。

## 3. 状态标记（稿件内）

| 标记 | 含义 | 去向 |
|-|-|-|
| `[S:statement_id]` | 事实论断溯源 | 校验悬空 + 双向映射 |
| `[C:key]` | 引用标记 | 校验定义 + 支撑关系 |
| `[缺失]` | 应有无，如缺图注/声明字段 | 写入 uncertainty |
| `[待确认]` | 无法从材料确认 | 写入 uncertainty / pending_human |
| `[冲突待确认]` | 材料间冲突，并列各方+来源 | 写入 uncertainty |
| `[无法解析]` | 材料无法解析 | 写入 uncertainty / degradations |
| `[待核]` / `[无法核实]` | 人工复核点 | 写入 pending_human |

`check` 扫描稿件中的 `[缺失]` 等标记，`merge` 自动写入 `uncertainty`，保证“未确认项有记录”。

## 4. 引用最小可核格式

文末参考文献区统一为：

```text
[C:key] 作者. 题目. 期刊 年份;卷(期):页. DOI
```

- 作者/年份/期刊/卷期/DOI 必须来自给定文献条目；取不到全文仅用给定元数据。
- 缺失字段写 `unknown`，**禁止杜撰 DOI/卷期**。DOI 只写材料中出现的原文。

## 5. 完整状态提升条件

`merge` 把 `status` 由 `partial` 提升为 `complete` 当且仅当同时满足：

1. `evidence` 无致命问题（无悬空 `[S:]`/`[C:]`、无无 trace 的 statement、无缺 locator/quote、
   无 `quote not_found`）；
2. `check` 无致命问题（图表编号连续、result.json 合法、sources 均能回溯）；
3. deliverable 已产出（`manuscript.md` 存在或 `deliverable` 字段非空）。

非致命告警（orphan claim/statement、定义未使用引用、`unverified/too_short` quote、待核标记）只写入
`uncertainty`/`pending_human`，不阻止 `complete`，但必须留下记录。
