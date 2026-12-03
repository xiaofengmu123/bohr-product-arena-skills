# 证据抽取规则与降级约定

## 1. 只抽取、不生成

脚本是确定性抽取器：只把材料里**逐字出现**的数值/单位、DOI、URL、引用标号、年份提取成事实；不生成结论、不补全数值、不猜测 DOI。模型综合（`analysis.md` 的叙述性结论）必须带证据锚点 `(locator)`，锚点必须能在 `evidence_map.json` 中找到。

## 2. 每条事实的三要素

- `quote`：包含该事实的整句原文，逐字取自材料，去空白后 ≤ 320 字符。
- `locator`：`<相对路径>#p<段落号>`，如 `materials/paper1.md#p3`；case.json 内字段用 `case.json[content]#p1`。
- `kind/value/unit`：`numeric`（数值+单位）、`percent`、`doi`、`url`、`citation`、`year`。

## 3. 冲突与缺失不隐藏

- 同一指标两个来源不一致：两条都保留，并在 `uncertainty` 里标 `source_conflict`。
- 材料没有的值：写 `not_reported` 或放入 `pending_human`，**不填示例值**。

## 4. 状态定义

| status | 含义 |
| --- | --- |
| `ok` | 发现材料并抽出可核验事实，主产物完整 |
| `partial` | 有产物但部分降级（编码回退、事实数达上限等） |
| `insufficient_evidence` | 无可读材料或未抽出事实，不编造 |
| `input_error` | 输入缺失/损坏到无法继续，但结果文件仍合法 |

## 5. 降级优先级（缺数据 / 缺软件）

1. 编码损坏 → `utf-8-sig`/`gb18030`/`latin-1` 依次回退，最后 `errors="replace"`，记入 `degradations`。
2. 单文件 > 2 MB → 跳过并记 `size_exceeded`，不读入内存。
3. `output_contract` 缺失 → 使用本文档化的默认契约，并在 `change_log` 说明。
4. 模型综合不可用 → 用确定性摘要兜底，`status` 保持诚实，绝不冒充"已综合分析"。
5. 任何中途异常 → 已有骨架 `result.json` 兜底，进程退出码非 0 也保证有合法产物。

## 6. 默认 output_contract（仅当题目未提供时）

```json
{
  "summary": null,
  "key_findings": [],
  "fact_table": [],
  "output_files": []
}
```

回填规则：`summary` 填摘要字符串；`key_findings` 填前 50 条格式化事实；`fact_table` 填完整证据事实表；`output_files` 填产物相对路径列表。题目若提供自己的 `output_contract`，按原键名回填，未知键给 `null`（列表型给 `[]`），不改名、不删键。
