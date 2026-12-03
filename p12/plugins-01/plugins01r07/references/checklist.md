# 复核检查清单与证据规则

本文件供 Agent 在阶段 2–4 逐条自检，也供评委复核产物是否可追溯。

## 一、证据溯源规则（科研场景硬要求）

1. 每个关键结论、数值、图元都必须能指回材料中的**逐字片段**，形式为 `locator + quote`。
2. `locator` 规范：`materials/paper.md#L3` 或 `materials/paper.md#L3-L5`；段落定位用 `#p3`。
3. `quote` 必须逐字来自原文；脚本 finalize 阶段会做空白归一化后的子串校验，
   不能回源的条目标 `verified=false`，记入 `uncertainty`，不得当作已证实结论。
4. 冲突信息不隐藏：同一指标多个来源不一致时，两条都记录并标 `source_conflict`。
5. 不虚构引用、DOI、数值、评分；缺失写 `pending_human` 或 `not_reported`。

## 二、证据映射（evidence_map.json）格式

```json
{
  "evidence": [
    {"claim": "结论一句话", "locator": "materials/x.md#L3-L5", "quote": "原文逐字片段"}
  ],
  "conflicts": [
    {"metric": "指标名", "a": {"locator": "...", "quote": "..."}, "b": {"locator": "...", "quote": "..."}}
  ]
}
```

Agent 从 `evidence_candidates.json` 中选取相关性最高的候选，逐条回填 `claim/locator/quote`。
相关性低但原文已有的候选不必全部保留，宁少勿滥。

## 三、评分维度对应自检（六维）

| 维度 | 自检问题 | 产物落点 |
| --- | --- | --- |
| 真实困难(15) | 材料能说明研究什么、卡在哪、影响后续研究吗？ | proposal.md + evidence_map |
| 开发理由(15) | 说明了哪一步值得改进、为何选该形式吗？ | proposal.md |
| 新增能力(15) | 列出可在 DSH 中核对的具体操作与产物吗？ | proposal.md + artifacts |
| 结果可靠(15) | 每条结论能回源、换材料可复现吗？ | evidence_map verified=true |
| 实际使用(20) | 有证据说明已用于自己研究哪一步吗？无则如实标 pending | proposal.md + pending_human |
| 实际改善(20) | 有可核实的质量/错误/工作量变化，且计入成本后仍成立吗？ | self_assessment.md |

## 四、诚实性底线

- 无真实使用证据时，「真实使用与科研收益」维度不得编造分数或使用记录，应标 `pending_human`。
- 材料不足时，产物是"材料不足 + 缺口清单"，不是示例填充。
- `status` 判定只依据实际完成情况：`ok` 需主稿、自评、可回源证据齐全；否则 `partial`；
  无材料为 `insufficient_evidence`；输入不可读为 `input_error`。

## 五、健壮性与可复现

- 空输入目录、坏 JSON、坏编码、缺参数、写盘失败：退出码 0，写合法 `result.json`，不抛异常。
- 同一输入两次运行结果一致（除 `runtime` 时间戳外）：排序固定、`sort_keys=True`、无随机性依赖（`--seed` 仅占位）。
- 交付前必须跑 `python3 scripts/main.py --mode verify`，确保全部 PASS。
