# 约定与 Schema（Conventions）

本文定义 Skill 的标记语法、`material_index.json` 与 `result.json` 的精确结构。SKILL.md 是运行主纲，本文是其补充规范。

## 1. 标记语法

- `[S:claim_id]`：事实溯源标记，紧跟数字/单位/样本量/图注/关键结论之后。claim_id 形如 `S1`、`S2`。
- `[C:key]`：引用标记，紧跟被引论断之后。key 形如 `C1`、`C2`。
- 文末参考文献区用 `[C1] 作者. 题目. 期刊 年份;卷(期):页. DOI` 逐条定义。
- 同一来源多处出现可复用同一 claim_id；同一引用多处出现可复用同一 key。

## 2. `material_index.json`（/app/work/，init 产出、Step 1 回填）

```json
{
  "case_id": "来自 case.json 的 id/case_id",
  "created_ts": "ISO 时间",
  "materials": [
    {"id": "M1", "rel": "materials/exp1.pdf", "ext": ".pdf",
     "bytes": 123456, "parse_status": "parsed|unparsed|binary|truncated",
     "text_file": "texts/M1.txt"}
  ],
  "claims": [
    {"claim_id": "S1", "material_id": "M1",
     "locator": "materials/exp1.pdf#p3", "quote": "材料逐字原文",
     "type": "number|unit|sample|figure|conclusion|citation"}
  ],
  "citations": [
    {"key": "C1", "authors": "...", "year": "2024", "title": "...",
     "journal": "...", "volume": "...", "pages": "...", "doi": "...",
     "locator": "材料位置", "quote": "材料逐字原文"}
  ],
  "conflicts": [{"item": "描述", "sources": ["M1", "M2"]}],
  "gaps": [{"item": "描述"}]
}
```

- `quote` 必须是材料原文字串；取不到写 `[无法解析]`。
- `locator` 用 `材料相对路径#页码/段落` 形式；取不到页码用文件级定位。
- 二进制材料（docx/pptx/xlsx/图片）无法用脚本抽取文本时，`parse_status` 标 `binary`/`unparsed`，正文仍须由 Agent 用可用工具读取后写 quote。

## 3. `result.json`（/app/output/，必产出）

顶层键 = `case_id` + **`output_contract` 的全部字段** + 固定附加字段：

```json
{
  "case_id": "case-xxx",
  "<contract_field>": "null | [] | 实际产物",
  "deliverable": "output/manuscript.md",
  "status": "complete|partial|insufficient_evidence|input_error|failed",
  "sources": [
    {"id": "S1", "locator": "materials/exp1.pdf#p3", "quote": "...", "type": "claim"},
    {"id": "C1", "locator": "...", "ref": "作者 年份", "type": "citation"}
  ],
  "uncertainty": [{"kind": "quote_not_found|dangling_claim|...", "item": "..."}],
  "pending_human": [{"item": "描述", "why": "原因"}],
  "change_log": [{"ts": "...", "step": "init|...", "note": "..."}]
}
```

- `output_contract` 字段：以 case.json 的 `output_contract` 为准；若为 dict 取键、若为 list 取元素名；未定义时默认 `deliverable`、`fact_source_map`、`version_limits`。键名原样保留，未知键不改名不删除，缺值给 `null`/`[]`。
- 主稿件为 `/app/output/manuscript.md`（可编辑 Markdown）；要求 docx/xlsx/pptx 时另渲染真实 PDF/PNG 预览，路径写入对应 contract 字段。

## 4. `status` 语义（诚实原则）

| 状态 | 含义 |
|-|-|
| `complete` | 无悬空标记、无缺 trace、无逐字不匹配、deliverable 已产出 |
| `partial` | 有缺口/冲突/未验证项，但已产出部分可编辑产物 |
| `insufficient_evidence` | 无可用材料且无产物 |
| `input_error` | case.json 坏 JSON/坏编码/结构非法 |
| `failed` | 脚本未处理异常，且无法降级 |

## 5. 证据校验口径（`evidence` 命令）

- 对每条 claim：要求 `locator` 非空、`quote` 非空且非 `[无法解析]`。
- 若材料文本可抽取：将 `quote` 与材料文本做空白归一化后判断逐字子串；不匹配记 `quote_not_found`。
- 若材料无法自动抽取文本（`binary`/`unparsed`）：记 `quote_unverifiable`，不当作硬失败，但须写入 `uncertainty`。
- `[C:key]` 必须在索引 `citations` 存在，且文末参考文献区有定义行；索引中定义了但正文未使用的引用记 `unused_citation`。

## 6. 可移植性

- 脚本仅用 Python 标准库，Python ≥ 3.9；`pdftotext` 缺失时 PDF 材料标 `unparsed`，不崩溃。
- 所有命令重复运行结果一致（无随机性）；坏 JSON/坏编码/空输入均返回退出码 0 并写合法结果。
