# 证据溯源规则

科研场景的硬要求：每个关键结论、数值、图元都能指回材料中的逐字片段。本文规定 locator 格式、quote 要求、evidence_map 结构与冲突处理。以下 JSON 均为**示意结构，非任何正式案例答案**。

## 1. locator 格式

| 元素 | 格式 | 说明 |
|---|---|---|
| 正文块 | `p{page}.col{col}.b{block}` | 页码、栏、块序号（块序号来自 `sortblocks` 输出） |
| 表格单元格 | `p{page}.t{row}.{col}` | 页码、行、列 |
| 图/题注 | `p{page}.f{n}` | 页码、图序号 |
| 公式 | `p{page}.eq{n}` | 页码、公式序号 |
| 代码/日志/README | `{file}:{line}` | 相对路径、行号 |

页码以材料实际页码为准；OCR 来源在 `type` 标 `ocr`。

## 2. quote 要求

- `quote` 必须是材料中**逐字原文**（含大小写、标点、上下标与特殊符号），不得改写、不得翻译后冒充原文。
- 转述或换算后的结论单独写入字段值，`quote` 只放支撑原文。
- 表格值：quote 写所在单元格或该行原文；公式值：quote 写原式；图元：quote 写题注或图内可读文字。
- 无法逐字复制（如 OCR 噪声、乱码）时，quote 放"可读的最近原文"并给 `extraction_failed`/`low_confidence`，不允许用"大致是……"代替原文。

## 3. sources 与 evidence_map 结构

```json
{
  "sources": [
    {"locator": "p3.col1.b7", "quote": "The reported accuracy is 0.941.", "page": 3, "type": "text"}
  ],
  "evidence_map": {
    "answer": ["p3.col1.b7"],
    "method": ["p2.col2.b3"]
  }
}
```

- `sources` 去重：同一 locator 只出现一次；`evidence_map` 引用 locator 字符串，不复制整条 source。
- 每个非 null 的契约字段都应有对应 `evidence_map` 条目；verify.py 会对"有证据但值为 null"给出软告警。

## 4. 冲突处理

同一指标在多处出现且不一致时（如论文表 1 与代码默认值不同）：

```json
{
  "uncertainty": {
    "conflicts": [
      {
        "field": "learning_rate",
        "candidates": [
          {"value": 0.001, "locator": "p4.t2.3", "quote": "lr = 1e-3"},
          {"value": 0.01, "locator": "scripts/train.py:41", "quote": "lr: 0.01"}
        ],
        "note": "paper table vs code default differ; both retained"
      }
    ]
  }
}
```

两项都记录、标 `source_conflict`，并在字段值处说明取值依据（论文明确给出 / 从代码推断 / 自行设定三类必须区分）。

## 5. 置信度

- 正常有据结论不标置信度；只有存在具体理由时才用 `low_confidence`：材料表述模糊、单一来源、OCR 噪声、图表像素读数、跨栏归属不确定。
- `low_confidence` 项写明 `field`、`reason`、`locator`，缺一不可。
- 置信度不是护身符：即便标 `low_confidence`，也不能编造 quote 或数值。

## 6. 复现证据链（复现类案例追加）

复现类案例的 `reproduction` 各条目同样走证据链：材料定位回论文/README/仓库；参数复原给出论文值、代码默认与调和值；比较表给出论文值、复现值、容差、绝对差与判定；归因给出原因类别（环境/数据/实现/描述不足/未知）与支撑证据。**每一步都要能按记录独立复核。**
