# 证据溯源规则（evidence-rules）

本 Skill 的核心承诺：**每一条关键结论/数值/图元都能回到材料中的逐字片段**。违反以下任一条即为"编造或不可核对"，属硬性失败。

## 1. locator 格式

定位符用「文件 + 节段」形式，与输入目录内的相对路径一致，例如：

- `materials/paper.md#p3`（第 3 段）
- `materials/table.json#row5`
- `task.md#L12-L16`
- `materials/interview.docx#第4节`

定位符必须真实存在、可被复核人顺着找到。找不到节段就用文件名 + 行号范围；再不行就在 `quote` 里保留足够上下文并标 `locator=best_effort`。

## 2. quote 逐字性

`quote` 是材料中的**逐字原文**，不改写、不概括、不"翻译成自己的话"。允许保留原文错别字（用 `[sic]` 标注）。抽取的是概括/推断时，不能写进 `quote`，应写进 `claim` 或 `inference` 字段并降低置信度。

## 3. 字段约定（evidence_map 每项）

```json
{
  "claim": "结论/数值的陈述",
  "value": "数值（如有）",
  "unit": "单位（如有，原文无则 null）",
  "locator": "材料内定位",
  "quote": "逐字原文",
  "confidence": "high|medium|low",
  "flag": "无|source_conflict|not_reported|pending_human"
}
```

## 4. 冲突与缺口

- 同一指标两个来源不一致：两个都记，各自带 locator + quote，并标 `flag="source_conflict"`。
- 材料里没有：标 `not_reported`，不猜测。
- 需要研究者/工具补齐：标 `pending_human` 并在 `pending_human` 列表写明待办。
- 不虚构引用、DOI、页码；缺失一律 `not_reported`/`pending_human`。

## 5. sources 格式

`sources` 列出实际读入的材料：`{"path": 相对路径, "role": "paper|note|table|transcript|other", "readable": bool}`。
只列真实读入的文件，不列"计划读"的文件。
