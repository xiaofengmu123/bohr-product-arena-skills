# 三段式中间表示与可复核规范

本包的核心设计取舍：**不把「图稿 → 成品」做成一步黑盒，而是把图面上的每个
文字元素提升为一等对象**，用三个结构化 JSON 记录「图上有什么 → 要改什么 →
改成了什么」。任何一处文字改动都能回到源码片段复核，改数据后可重跑而不整张
重画。

## 1. text_inventory.json（提取态）

由 `python scripts/main.py extract` 生成，只记录、不改图。每个元素：

```json
{
  "schema_version": "1.0.0",
  "case_id": "G04-xxxx",
  "items": [
    {
      "index": 0,
      "id": "t1",
      "content": "Endoplasmic Reticlum",
      "x": "40", "y": "60",
      "font_family": "Arial", "font_size": "16", "fill": "#000000",
      "text_anchor": "start", "has_tspan": false,
      "locator": "figure.svg#0",
      "source_figure": "figure.svg"
    }
  ]
}
```

- `locator` 格式：`<文件名>#<文档序索引>`，apply 阶段按 index → id → old_text
  三级回退定位，保证无 `id` 的 SVG 也能稳定命中。
- 位图（PNG/JPG）没有文本层，extract 会记入 `ocr_needed`，由 Agent 用读图
  工具人工建立 inventory，并在 `basis` 标 `ocr`。

## 2. plan.json（决策态）

由 `model` 命令从 inventory 生成模板，Agent 填写每处的决策。action 四态：

| action | 语义 | 关键字段 |
|-|-|-|
| `keep` | 不改（已正确/保护项） | status |
| `replace` | 错别字/术语修正，只改文本层 | new_text |
| `translate` | 整处替换为译文 | translation |
| `append_bilingual` | 保留原文，在其上/下加译文对照 | translation + bilingual |

```json
{
  "schema_version": "1.0.0",
  "case_id": "G04-xxxx",
  "mode": "correct_and_bilingual",
  "protected": ["TP53", "AKT", "PCR"],
  "edits": [
    {
      "id": "t1", "index": 0, "locator": "figure.svg#0",
      "old_text": "Endoplasmic Reticlum",
      "new_text": "Endoplasmic Reticulum",
      "action": "replace", "translation": null,
      "evidence_id": "ev_001",
      "reason": "Reticlum -> Reticulum 拼写修正",
      "status": "confirmed", "keep_symbol": false
    }
  ]
}
```

- `protected`：基因/蛋白符号、缩写、单位、拉丁学名、面板字母等，翻译时保持
  不变，禁止机翻。
- `status` 五态：`confirmed`（quote 支撑）、`inferred`（合理推断，写 reason）、
  `pending_human`（需人工）、`conflict`（来源冲突）、`not_reported`（未记载）。
- 未决定就保持 `keep` + `not_reported`，绝不静默改字。

## 3. figure_model.json（终态）

由 `apply` 生成，是「改完后」的机器可读模型，用于复核与重绘：

```json
{
  "schema_version": "1.0.0",
  "case_id": "G04-xxxx",
  "source_figure": "figure.svg",
  "mode": "correct_and_bilingual",
  "protected": ["TP53"],
  "texts": [
    {"id": "t1", "index": 0, "old_text": "Endoplasmic Reticlum",
     "new_text": "Endoplasmic Reticulum", "translation": null,
     "langs": ["en", null], "action": "replace", "evidence_id": "ev_001"}
  ],
  "applied_count": 3, "missing_count": 0
}
```

`missing_count > 0` 表示 plan 里有 target 未命中，必须回查 inventory 或 SVG，
不得在 result.json 中伪装成功。

## 4. evidence_map.json（证据态）

每个关键改动一条，locator + 逐字 quote 缺一不可：

```json
{
  "items": [
    {"id": "ev_001", "claim_kind": "correction",
     "claim": "Endoplasmic Reticlum 修正为 Endoplasmic Reticulum",
     "source_ref": "figure.svg", "locator": {"index": 0},
     "quote": "Endoplasmic Reticlum",
     "status": "confirmed", "basis": "text", "maps_to": ["t1"]}
  ]
}
```

- `basis`：`text`（SVG 文本层）或 `ocr`（读图识别，需人工复核）。
- `maps_to` 指向 inventory/plan 的元素 id；apply 把 `data-evidence-id` /
  `data-source-ref` 写回 SVG 文本元素，实现图元↔证据双向互指。

## 5. 重绘与可复核性

- 改一处文字 = 改 plan.json 一条 edit → 重跑 `apply` → 重跑 `export`，图形层、
  坐标、配色不动。
- 同一输入两次运行结果一致：inventory 按文档序枚举、apply 按 index 命中，
  布局无随机量。
- 中间产物全部落 `/app/work/`，最终只把必要信息（provenance/evidence_map/
  intermediate_artifacts）合并进 `/app/output/result.json`。
