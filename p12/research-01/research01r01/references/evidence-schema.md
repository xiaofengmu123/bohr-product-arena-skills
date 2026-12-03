# 证据结构与逐字回源规范

本 Skill 的证据溯源采用"二级定位"：`locator` 既给出人类可读的位置（页/节/表/段），又给出机器可复现的字符区间与哈希；`evidence_map.json` 对每条 quote 做逐字回源校验并记录匹配偏移。

## 1. locator 字段

```json
{
  "unit_type": "page|section|table|para|figure",
  "unit_id": "p3 §2.2",
  "char_start": 120,
  "char_end": 340,
  "quote_hash": "sha256:abcd1234ef567890"
}
```

- `unit_type` + `unit_id` 为必填，是人阅读时的定位锚点。
- `char_start`/`char_end` 为可选，是 quote 在抽取文本中的字符区间（含首不含尾）。
- `quote_hash` 由脚本自动补齐：`sha256: + 前16位十六进制`，对空白归一化后的 quote 计算，用于跨环境比对同一证据是否被改动。

## 2. quote 逐字回源规则

1. `quote` 必须逐字取自材料抽取文本，不得改写、缩写或翻译。
2. PDF 等二进制材料先在 P2 阶段用 `pdftotext -layout <pdf> <work>/extracted/<relpath__xxx>.txt` 抽取，quote 以抽取文本为准。
3. 抽取文本命名规则：把源相对路径中的 `/` 或 `\` 替换为 `__`，`.pdf` 后缀改为 `.txt`。例：`materials/a.pdf` → `materials__a.txt`，写入 `<work>/extracted/`。
4. 校验方法：对 quote 与材料文本做**空白归一化**（连续空白折叠为单空格、去首尾空白），再做子串匹配；仅折叠空白与统一 Unicode 引号/连字符，不改动词形。匹配成功则 `verified=true` 并记录 `match_offset`；失败则 `verified=false` 并记入 `quote_integrity.failed`。

## 3. evidence_map.json 结构

```json
{
  "case_id": "…",
  "conclusion_index": {"C1": {"text": "…", "strength": "…", "evidence_ids": ["E1"]}},
  "subquestion_index": {"SQ1": {"question": "…", "dependencies": [], "parallel_group": null, "evidence_ids": ["E1"]}},
  "source_index": {"materials/a.pdf": {"kind": "pdf", "evidence_ids": ["E1"]}},
  "evidence_records": [{
    "id": "E1", "subquestion": "SQ1", "source": "…", "locator": {…},
    "quote": "…", "claim": "…", "judgment": "…", "conclusion_ids": ["C1"],
    "quote_integrity": {"verified": true, "method": "normalized_substring_match",
      "matched_in": "…", "match_offset": 0, "note": ""}
  }],
  "quote_integrity": {"verified": 3, "failed": 0, "failed_ids": [], "total": 3}
}
```

三个索引分别回答"结论由哪些证据支撑""每个子问题覆盖了哪些证据""每个来源贡献了哪些证据"，比单一证据矩阵更细、更可复核。

## 4. 证据判定 judgment

| 值 | 含义 |
|---|---|
| `supports` | quote 直接支持该 claim |
| `partial` | quote 仅部分支持 |
| `unsupported` | 材料内未找到支持 |
| `conflicts` | 与另一证据冲突 |
| `extraction_failed` | 无法从材料抽取文本（需 OCR/人工） |

## 5. 冲突证据记录

冲突不写"尚存争议"了事，逐条并列来源与裁决：

```json
{"source_a": "materials/a.pdf", "source_b": "materials/b.pdf",
 "issue": "同一指标量级不同", "resolution": "未裁定，并列呈现",
 "status": "unresolved", "evidence_ids": ["E1", "E2"]}
```

`status` 为 `resolved`（有依据裁定）或 `unresolved`（转 `undetermined`/`pending_human`）。
