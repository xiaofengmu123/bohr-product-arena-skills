# 输出契约与 schema（conventions）

本文件定义 `/app/output/result.json`、`/app/output/replacement.md` 与
`/app/work/material_index.json` 的字段约定。脚本按此 schema 读写；Agent 按此 schema 落盘增量结果。

## 1. result.json（顶层）

顶层键 = `case_id` + 题目 `output_contract` 的全部字段 + 下列固定附加字段。未知键不删、不改名；
`output_contract` 缺失值时给 `null`/`[]`。

| 键 | 类型 | 说明 |
|-|-|-|
| `case_id` | string | 来自 `/input/case.json` 的 `id`/`case_id`，缺省取 `C0X` 或文件名 |
| `status` | string | `complete \| partial \| insufficient_evidence \| input_error \| failed` |
| `status_message` | string | 状态的中文原因（可选但建议） |
| `result` | object | 主结果，见下 |
| `evidence` | array | 细粒度证据映射，见下 |
| `sources` | array | 材料与文献来源条目 |
| `uncertainties` | array | 未报告 / 冲突 / 权限 / 适用边界，与题面"统一输出字段"语义一致 |
| `pending_human` | array | 需人工复核的项 |
| `change_log` | array | 每次改动的 `{ts, step, note}` |

## 2. result（主结果）

```json
{
  "replacement_doc": "/app/output/replacement.md",
  "passages": [
    {
      "id": "E01",
      "original": "原稿逐字句段",
      "revised": "可直接粘贴的替换稿",
      "change_summary": "改了什么、为什么（对应编辑目标）",
      "fidelity": {
        "preserved_facts": ["保留的数值/单位/样本量"],
        "preserved_citations": ["引文落点与归属"],
        "claim_strength": "论断力度前后对照（不变/收敛/…）",
        "risks": ["[待复核]项"]
      },
      "evidence": [{"claim_id": "…", "kind": "…", "locator": {…}, "quote": "…", "preserved": true, "note": ""}]
    }
  ]
}
```

`passages` 每段都必须同时出现在 `replacement.md` 中，保证"可直接粘贴"与"程序可核对"双轨一致。

## 3. evidence（细粒度证据映射，本版强化点）

每条证据一个对象：

```json
{
  "claim_id": "C01-E03-f1",
  "kind": "fact|number|citation|claim_strength|method|term|scope",
  "locator": {"source": "C01_固定案例.docx", "paragraph": 5, "char_spans": [{"start": 12, "end": 45, "text": "…"}]},
  "quote": "材料原文逐字片段",
  "revised_text": "对应改稿句",
  "preserved": true,
  "note": "保留/修改/待确认的说明"
}
```

- `locator + quote` 缺一不可；`quote` 必须是材料原文字串，取不到标 `[无法解析]`。
- `revised_text` 使"原文事实 ↔ 改稿句"一一对应，支持逐条复核；这就是本包相对通用论文包的更细设计取舍。

## 4. replacement.md（人读稿件）

逐段结构：

```markdown
## E01
**原文**：…
**替换稿**：… [S:C01-E01-f1]
**改动说明**：…
**保真核对表**：
| 核对项 | 原文依据 | 改稿落点 | 状态 |
|-|-|-|-|
| 数值/单位 | … | … | 保留 |
| 引文归属 | … | … | 保留 |
| 论断力度 | … | … | 保留 |
```

`[S:claim_id]` 标记必须能在 `result.json` 的 `evidence` 或 material_index 中按 `locator + quote` 回溯。

## 5. material_index.json（工作索引）

```json
{
  "case_id": "C01",
  "inputs": {…},
  "targets": [{"id": "E01", "paragraph_index": 5, "char_spans": […], "original": "…", "source": "…"}],
  "claims": [{"claim_id": "…", "kind": "…", "locator": {…}, "quote": "…"}],
  "citations": [],
  "conflicts": [],
  "gaps": [],
  "errors": []
}
```

`targets` 由 `scripts/main.py extract` 从 `.docx` 真实解析（编号 + 黄色高亮）生成；Agent 复核后按需修正，
但 `quote` 必须保持原稿逐字，不得按领域常识补写。

## 6. status 语义

- `complete`：无悬空、无缺 trace、无缺口，replacement.md 与全部 E0X 替换稿齐备；
- `partial`：已产出部分替换稿或核对表，但存在缺段/缺 trace/缺核对项；
- `insufficient_evidence`：材料不足以定位或完成改写（如无 docx、无法解析高亮）；
- `input_error`：输入损坏（坏 JSON/坏编码/空输入）但已写合法结果；
- `failed`：脚本或处理失败，但已保留骨架并记录 `errors`。

不得虚标 `complete`；有缺项就写 `partial` 并写 `uncertainties`/`pending_human`。
