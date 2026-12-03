# 证据抽取与溯源规则（references）

Agent 写初稿、复核时必须遵守。目标是**每个可被引用的数值/结论都能回到原文核对**。

## 1. 逐字引文（quote）是硬要求

- `quote` 必须是从材料原文截取的连续片段，禁止改写、翻译、补全。
- `locator` 是定位符：文本用 `relpath#L行号`，CSV 用 `relpath#r行:c列`，JSON 用 `relpath#$路径`。
- 引用一个数值时，先读它的 `quote`，确认单位与上下文，再写入初稿；初稿中用 `[fact_id]` 标记出处。

## 2. 置信度（confidence）

| 值 | 含义 | 典型情形 |
|---|---|---|
| `high` | 数值带单位、来自规整材料 | 正文/CSV/JSON 中的带单位数值 |
| `medium` | 数值无单位或来自 JSON 标量 | 正文裸数字、JSON 数字 |
| `low` | 疑似解析问题 | 坏 CSV、截断 |

- 置信度只描述**抽取本身**是否可靠，不描述结论的科学强度。
- 写初稿时，`low` 置信度的事实不得作为关键结论依据。

## 3. 冲突不隐藏

- `detect_conflicts` 用"规范化度量键 + 不同值"做**启发式**检测，可能误报。
- 出现 `source_conflicts` 时：两个值都保留，在初稿中并列说明，标 `[待核对]`，并列入 `pending_human`。
- 禁止只选一个"顺眼"的值而丢弃另一个。

## 4. 确定性

- 文件遍历、fact_id 赋值、冲突排序都按字典序，无随机数、无时间依赖（`runtime` 时间戳除外）。
- 同一输入运行两次，`evidence_map` 的 `fact_id/locator/quote/value` 必须逐项一致。

## 5. 不编造

- 材料没有的数值、单位、引用、DOI、年份一律不写；缺则 `pending_human` 或 `not_reported`。
- 二进制材料（PDF/docx/xlsx）未解析时，不得"猜测"其中数值；只能写"该材料未解析，见 degradations"。
- 空输入返回 `insufficient_evidence`，列出缺口，退出码 0。
