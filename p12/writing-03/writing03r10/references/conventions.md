# 保真改写 Skill · 字段与契约（conventions）

本文件定义脚本读写的 schema，SKILL.md 执行流程据此调用；所有脚本仅用 Python 标准库。

## 1. result.json 顶层契约

统一字段（题面要求） + 固定附加字段 + output_contract 回填键。核心键不因 contract 同名键覆盖。

| 键 | 类型 | 语义 |
|-|-|-|
| case_id | string | 来自 `/input/case.json` 的 `id`/`case_id`，缺省用 case.json 文件名 |
| result | object/null | 主结果：`{deliverable, segments{E0X:{replacement,epistemic_status,kept_reason}}, fidelity_checklist[]}` |
| evidence | array | 逐段 `{segment_id, locator, original_quote, replacement, kept_reason, epistemic_status, protected_element_ids[]}` |
| status | string | `complete / partial / insufficient_evidence / input_error / failed`，与实际完成度一致 |
| uncertainties | array | 未报告、冲突、缺失、适用边界与自动校验告警 |
| sources | array | 每条事实/条件的 `{id, segment_id, category, locator, quote}` |
| pending_human | array | verdict ∈ risk/pending_review 的待人工复核项 |
| change_log | array | `{ts, step, note}`，从骨架到成稿每次改动留痕 |
| errors | array | 解析失败、脚本失败等如实记录 |
| runtime | object | `{started_at, seconds, merged_at}` |
| deliverable | string | `rewrites.md` |
| fidelity_map | string | `fidelity_map.json` |

`output_contract` 其余键：`init` 时按原样回填（未知键不删不改名）；缺值给 `null`/`[]`/`false`，
数值型缺值给 `null`，不伪造数字。

## 2. segment_index.json（中间表示）

```json
{
  "case_id": "C01",
  "docx": "/input/.../C01.docx",
  "source_sha256": "…",
  "paragraphs": [{"index": 0, "text": "…", "has_yellow": false, "highlight": []}],
  "segments": [
    {
      "segment_id": "E01",
      "para_index": 3,
      "locator": "document.xml#p3",
      "quote": "逐字原文段落",
      "highlighted_spans": ["具体高亮表达"],
      "has_yellow": true,
      "diagnosis": {"problem": "…", "action": "…"},
      "epistemic_status": "planned",
      "protected_elements": [ … ],
      "replacement": "改后段落（干净文本）",
      "kept_reason": null,
      "removed_notes": []
    }
  ]
}
```

`locator` 采用 `document.xml#p<段落序号>`；quote 必须为原文字串，取不到标 `[无法解析]`。

## 3. 保护元素（protected_elements）schema

```json
{
  "id": "E01-F1",
  "category": "strength",
  "original_quote": "逐字原文片段",
  "locator": "document.xml#p3",
  "rewritten_quote": "改稿对应片段（或与原文相同）",
  "verdict": "preserved",
  "note": ""
}
```

- category ∈ `fact / term / method / cite / scope / strength`（六维，见 SKILL.md §5）。
- verdict ∈ `preserved / adjusted / removed / risk / pending_review`。
  - preserved/adjusted：`rewritten_quote` 必须存在，且等于 `original_quote` 或为 `replacement` 子串。
  - removed：须在 `removed_notes` 或元素 `note` 说明删除理由。
  - risk/pending_review：进入 uncertainties/pending_human，不得静默。
- `original_quote` 必须能被 `segment.quote` 逐字包含，否则 evidence 校验报错。

## 4. epistemic_status（论断力度状态）

∈ `observed / interpreted / planned / exemplified / explained / concluded / mixed`。
改写前后必须一致；跨档即视为保真错误，常见禁止项：

- plan → completed（方案写成已完成）
- descriptive → causal（描述关系写成因果）
- 有限发现 → 普遍结论
- 引文/示例归属移动

## 5. rewrites.md（主替换稿）

干净、可直接粘贴，**不含任何 `[S:]`/`[C:]` 内联标记**。结构：

```markdown
# 保真改写稿（仅 E01–E08，可直接替换）

## E01
<改后段落文本>

## E02
<改后段落文本>
```

未编号段落不得出现、不得改动；保留例外（如 C01E01 原样保留）须写明 kept_reason。

## 6. fidelity_map.json（核对表镜像）

`merge` 从 segment_index.json 机械生成，字段与 §2 段对象一致，供评审直接查看，
保证正文与核对表同一来源，避免两份文本漂移。

## 7. 状态语义

| status | 触发 |
|-|-|
| complete | 证据/检查全过、rewrites.md 存在、每段 replacement 已填 |
| partial | 已产出但存在缺项/未核/冲突 |
| insufficient_evidence | 无 docx 或无编号段（材料不足） |
| input_error | case.json 坏 JSON/坏编码 |
| failed | 脚本异常（保留已落盘骨架，errors 记录） |

## 8. 确定性

脚本不引入随机性；同一输入重复运行产出相同 result.json 骨架与段索引；
收口 status 由证据/检查报告与产物存在性确定性判定。
