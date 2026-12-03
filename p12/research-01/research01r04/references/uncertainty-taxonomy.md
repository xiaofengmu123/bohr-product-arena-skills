# 降级与不确定性分类法

本 Skill 的变体侧重点：**缺数据不编造，边界显式化**。所有"无法判断"的部分都落进下面四类结构化字段，每条带"缺什么、影响哪条结论、如何补救"，取代"尚存争议/资料不足"这类套话。

## 1. limitations（限制）

每条为对象，说明本次运行的边界与影响面：

```json
{"id": "lim_1", "scope": "输入|工具|时间|材料|方法",
 "reason": "具体原因（如：仅提供摘要，无全文）",
 "impact": "影响哪条结论 C? 的哪一部分",
 "mitigation": "如何补救（如：人工补全文、标 inferred）"}
```

`scope` 只从 `输入 | 工具 | 时间 | 材料 | 方法` 中选。

## 2. uncertainty（不确定性）

四类，均结构化：

- `conflicts`：证据互相冲突。字段 `source_a/source_b/issue/resolution`；`resolution` 无依据就写 `undetermined`。
- `biases`：来源偏倚。字段 `{source, bias_type, description, mitigation}`；`bias_type` 如 `publication_bias | selection_bias | language_bias | reporting_bias | funding_bias`。
- `gaps`：研究空白。字段 `{subquestion, gap_type, description, needed_for}`；`gap_type` 只从 `检索缺口 | 证据缺口 | 方法缺口` 选（脚本按英文键值 `retrieval_gap | evidence_gap | method_gap` 校验）。
- `undetermined`：现有材料无法裁定。字段 `{item, reason, needed_to_decide}`。

## 3. degradations（运行降级）

记录解析/读取/工具层面的降级，每条带影响面：

```json
{"id": "deg_…", "path": "materials/a.pdf", "kind": "encoding_fallback|file_too_large|extraction_failed|tool_failed",
 "detail": "发生了什么", "impact": "影响哪部分证据/quote 校验"}
```

## 4. pending_human（待人工）

只放"需要人才能补全"的缺口，每条 `{id, item, why_blocked, action}`；AI 自己能在本预算内完成的不要写进来。

## 5. 判定顺序（防编造）

1. **材料内有逐字支持** → `supports`，可进结论。
2. **材料内有部分/矛盾信息** → `partial` / `conflicts`，结论强度降级。
3. **材料内没有，但方法可外推且明确标注** → `inferred`，写入 `gaps`。
4. **完全无法判断** → 不进结论，写入 `undetermined` / `pending_human`，`status=insufficient_evidence` 或 `partial`。

判定只依据实际读到的材料，不依据错误的领域标签补造数据。
