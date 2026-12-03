# 字段字典与受控词表

本文件定义 Nanopub Lite 的标准断言结构、字段语义、受控词表与定位语法。所有 JSON 字段名与取值在本文件中有唯一解释，便于下游程序直接解析与复用。

## 1. 顶层结构（output_contract 缺失时的回退）

```json
{
  "assertions": [ "断言数组，见 §2" ],
  "evidence_map": [ "可选：断言 id → 证据片段，与 assertions 合并亦可" ],
  "answer_summary": "人类可读结论摘要（字符串）"
}
```

若 `case.json` 提供 `output_contract`，则**原样回填全部字段键**（缺值 `null`/`[]`），再叠加 `status/sources/uncertainty/errors/degradations/pending_human/change_log`。

## 2. 断言结构（assertions[]）

| 字段 | 类型 | 说明 |
|---|---|---|
| `assertion_id` | string | 稳定唯一标识，如 `A001`，全文不重号 |
| `text` | string | 原子断言句：单主体+单关系+单对象，可独立判断真假 |
| `subject` | string | 主体（研究对象/指标/方法） |
| `relation` | string | 谓语（受控词表 §4） |
| `object` | string | 客体/值/结论 |
| `scope` | string | 条件、限定、量词、样本、上下文，不进断言本体 |
| `relation_type` | string | 关系类型（§4） |
| `evidence` | object | 见 §3 |
| `support_level` | string | 证据强度（§5） |
| `confidence` | number | 0–1，与 `support_level` 一致 |
| `source` | object | 见 §6 |

## 3. evidence 结构

| 字段 | 类型 | 说明 |
|---|---|---|
| `quote` | string | **逐字**取自原文的最小充分片段 |
| `locator` | string | 定位符（§7），真实存在 |
| `evidence_type` | string | 受控词表（§5 后） |

证据取「支持该断言的最短原文」；多余上下文不放。`quote` 必须与材料逐字一致，不得改写、概括或拼凑。

## 4. relation_type 受控词表

| 值 | 含义 | 示例谓语 |
|---|---|---|
| `claims` | 陈述/属性 | 表明、具有、是 |
| `compares` | 比较 | 高于、优于、显著不同 |
| `causes` | 因果/机制 | 导致、介导、依赖于 |
| `quantifies` | 量化 | 为、达到、占 |
| `has_part` | 组成/包含 | 包含、由…组成 |
| `exists` | 存在性 | 存在、观察到、检出 |
| `not_reported` | 未报告 | 原文未给出 |
| `conflict` | 来源冲突 | 两处不一致 |

`relation` 字段写具体谓语，`relation_type` 写上述分类，二者配合；不用自由文本堆砌。

## 5. support_level 与 evidence_type 受控词表

`support_level`：`supported`（直接证据充分）、`partial`（部分覆盖）、`indirect`（间接推论）、`unsupported`（找不到支撑）、`not_reported`（原文未报告）、`conflicted`（证据冲突）。

`evidence_type`：`direct_quote`（正文原文）、`figure`（图）、`table`（表）、`formula`（公式）、`metadata`（题录/作者/版本）、`inference`（多段组合推论）。

## 6. source 结构

`source_id / title / authors[] / year / doi / version / url`。只写材料中出现的值；缺失写 `null` 或 `not_reported`，**不得补造**。同一来源多文件复用同一 `source_id`。

## 7. locator 语法

- 文本：`materials/paper.md#par3`（第 3 段）或 `#L12`（第 12 行）
- PDF：`paper.pdf#p5.par2`（第 5 页第 2 段）
- 图表/公式：`paper.pdf#tab2`、`paper.pdf#fig3`、`paper.pdf#eq1`

定位符与 `work/evidence_corpus.jsonl` 中的 `locator` 一致，可直接回溯。

## 8. 质量规则（实际执行）

1. **粒度判据**：一个断言只含一个主体、一个谓语、一个客体；并列/因果/转折拆成多条。
2. **最小充分判据**：`quote` 去掉任何一个子句即不再支持该断言，则视为最小。
3. **去重与合并**：主体+关系+客体+scope 相同 → 合并为一条，`evidence` 保留多条；仅在可复现判定下合并。
4. **冲突保留**：两处证据相反时两条都记录并标 `source_conflict`/`conflicted`，不静默择一。

## 9. 20 条断言样例（示例，非正式案例结果）

以下仅演示**粒度、受控词表与证据定位**的写法，内容为虚构材料，不代表任何真实论文。

| id | subject | relation | relation_type | object | support_level | evidence_type |
|---|---|---|---|---|---|---|
| A01 | 实验组 | 相比对照组表现出 | compares | 更低的复发率 | supported | direct_quote |
| A02 | 复发率差异 | 具有 | claims | 统计学显著（P<0.05） | supported | direct_quote |
| A03 | 该效应 | 在…条件下 | claims | 高剂量组更明显 | partial | direct_quote |
| A04 | 机制 | 被…介导 | causes | 通路 X 激活 | indirect | inference |
| A05 | 样本量 | 为 | quantifies | n=120 | supported | metadata |
| A06 | 处理组 | 包含 | has_part | 安慰剂与两种剂量 | supported | direct_quote |
| A07 | 某标记物 | 在…中 | exists | 可被检出 | supported | direct_quote |
| A08 | 中位生存期 | 达到 | quantifies | 18.5 个月 | supported | figure |
| A09 | 表 2 | 记录 | claims | 各基线特征 | supported | table |
| A10 | 公式 (1) | 定义 | claims | 风险比计算方式 | supported | formula |
| A11 | 作者 | 报告 | claims | 无严重不良事件 | supported | direct_quote |
| A12 | 远期疗效 | 未报告 | not_reported | 5 年生存率 | not_reported | metadata |
| A13 | 亚组 A | 优于 | compares | 亚组 B | conflicted | direct_quote |
| A14 | 结论 | 取决于 | causes | 基线分层 | partial | inference |
| A15 | 样本 | 来自 | claims | 多中心队列 | supported | metadata |
| A16 | 随访时长 | 为 | quantifies | 中位 24 个月 | supported | direct_quote |
| A17 | 模型 | 采用 | claims | Cox 回归 | supported | direct_quote |
| A18 | 某基因 | 与…相关 | causes | 不良预后 | supported | direct_quote |
| A19 | 缺失数据 | 存在 | exists | 但未量化 | partial | inference |
| A20 | 方案 | 符合 | claims | 伦理审批 | supported | metadata |

每条样例在正式运行时都必须替换为真实 `quote` + `locator` + `source`；上表仅示范结构。
