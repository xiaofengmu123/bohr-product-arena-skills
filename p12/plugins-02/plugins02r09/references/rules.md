# 评分维度与证据规则

## 一、评分维度 → 产物字段映射

| 评分维度 | 分值 | result.json 字段 | 需要什么证据 |
|---|---|---|---|
| 真实困难 | 15 | `problem.real_difficulty` | 材料能说明：共同研究什么、配合在哪一步出问题、对研究有何影响 |
| 开发理由 | 15 | `problem.development_rationale` | 结合原有共享工具/脚本/Skill，说明哪项协作操作值得接入 DSH |
| 新增能力 | 15 | `plugin.new_capability` | 一位成员留下的材料/证据/方法，另一位能接着使用、核对或补充 |
| 结果可靠 | 15 | `plugin.reliability` | 共同产物及各自贡献可核对；换一份材料或修订一次仍能走通 |
| 实际使用 | 20 | `usage.actual_use` | 至少一位实际合作者留下的批注、修订记录或共同产物 |
| 实际改善 | 20 | `usage.actual_improvement` | 对照原流程核实减少了追问/返工/错用；计入整理、核对、维护成本后收益仍成立 |

**红线**：协作若全由作者模拟，「真实使用与科研收益」两项共 40 分记 0。因此 `usage` 没有真实合作者证据时只能写 `not_reported`，不得把样例说成实际使用。

## 二、证据溯源规则

1. 每个关键结论/数值/分歧，都要有 `locator + quote`，写入 `evidence_map`。
   - `locator` 形如 `case.json.records[3]`、`case.json.member_a[1]`、`materials/notes.md#p2`。
   - `quote` 是从材料中**逐字复制**的片段，不得改写。
2. 冲突不隐藏：同一指标两个来源不一致，两条都记录并标 `source_conflict`。
3. 不虚构引用、DOI、数值；缺失写 `not_reported` 或进 `pending_human`。
4. 状态诚实：材料不足 → `insufficient_evidence`；解析失败 → `input_error`；有产出但缺关键证据 → `partial`。

## 三、对账规则（确定性合并）

- **文献筛选**：以文献编号为键合并；两成员 `decision` 归一化后不同 → `conflict`；相同 → `agreed`；只有单一成员 → `single_member_only`（不确定性，不判分歧）。
- **配图核对**：每条面板记录抽取 `source / crop / notes`；缺 `source` 或 `crop` 标注「未关联/未标注」，不补造。
- **通用记录**：按共同标识合并，字段级不同标冲突；保留各成员原值。
- 排序、ID 归一化、输出顺序全部固定，保证同一输入重复运行结果一致。

## 四、自检所需的最小用例

交付前至少跑以下四种输入（用 `scripts/main.py`）：

1. 空目录 → 退出码 0，`status=insufficient_evidence`。
2. 坏 JSON（`case.json` 内容为 `{oops`）→ 退出码 0，`degradations` 记录，其余材料继续处理。
3. 缺参数 → `--input/--output/--work` 缺省指向 `/input`、`/app/output`、`/app/work`。
4. 正常双成员筛选样例 → 产出 `merged_records.csv` 与 `disagreements.md`，`conflicts` 计数正确。
