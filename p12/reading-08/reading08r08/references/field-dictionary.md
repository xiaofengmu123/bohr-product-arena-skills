# 字段字典与抽取规则

本文件是断言抽取的字段规范、受控词表与判定依据，供 Agent 在步 2–3 直接引用，供他人复用。

## 1. 断言字段（每条断言必填）

| 字段 | 类型 | 说明 |
|---|---|---|
| `assertion_id` | string | 稳定唯一标识，如 `a-0001`；同案例内不重复 |
| `text` | string | 单主体+单关系+单客体的原子断言句，本身可独立判断真假 |
| `subject` | string | 主体（研究对象、方法、指标、作者主张） |
| `predicate` | string | 关系（受控词表，见 §3） |
| `object` | string | 客体（数值、结论、被比较方、定义内容） |
| `scope` | string | 条件、限定、量词、人群/时间/样本范围，如「在 n=120 队列中」 |
| `relation_type` | string | 受控词表，见 §3 |
| `polarity` | string | `positive` / `negative`；否定类结论用 `negative` |
| `evidence` | object | `{quote, locator, evidence_type}`，见 §4 |
| `support_level` | string | `fully_supported` / `partially_supported` / `unsupported` / `not_reported` |
| `confidence` | number | 0–1；依据证据强度与推论距离，不写主观「很可能」 |
| `source` | string | 指向 `sources[].source_id`，来源链路完整 |

## 2. 来源元数据（`sources[]`，逐条必填）

`source_id`（去重主键）、`title`、`authors`、`year`、`doi`、`version`、`kind`（`paper`/`dataset`/`report`/`material`）、`locator_base`（材料相对路径）。

规则：元数据必须来自材料本身或题面给定的信息；材料未给出的字段填 `null` 并在 `uncertainty` 标注，**不虚构 DOI/作者/年份**。同一论文多文件去重到同一 `source_id`。

## 3. 关系类型受控词表（`relation_type`）

| 取值 | 含义 | 示例 |
|---|---|---|
| `claim` | 作者主张/论断 | 作者认为 X 有效 |
| `finding` | 实证发现/观测结果 | 实验测得 X=92.3% |
| `method` | 方法/设计/流程 | 采用随机对照设计 |
| `comparison` | 两臂比较（保留两臂与方向） | A 优于 B |
| `causation` | 因果（需因果证据，否则降级 `correlation`） | X 导致 Y |
| `correlation` | 相关/关联 | X 与 Y 正相关 |
| `quantification` | 量化值/指标 | 样本量 n=120 |
| `definition` | 定义/界定 | X 被定义为… |
| `classification` | 分类/归属 | X 属于 Y 类 |
| `citation` | 引用他人结果 | 据 Smith 等报告… |
| `condition` | 条件/前提 | 仅在…时成立 |
| `negation` | 否定/未发现 | 未观察到显著差异 |
| `recommendation` | 建议/结论性主张 | 建议进一步验证 |

判断顺序：先判 `quantification`/`comparison`/`causation`/`correlation` 等特异性关系，再回落到 `claim`/`finding`；无法归入者标注并写入 `uncertainty`，不用自由文本堆砌。

## 4. 证据绑定（`evidence`）与最小充分性

| 字段 | 说明 |
|---|---|
| `quote` | 原文**逐字**片段（UTF-8 原样复制），不做改写；跨段时用 `…` 连接并注明 |
| `locator` | 脚本生成的稳定定位：`materials/paper.pdf#p3.par2`（PDF）或 `materials/supp.md#par7`（文本） |
| `evidence_type` | `direct`（直接支撑断言）/ `indirect_inference`（需一步推论）/ `contextual`（背景）/ `not_reported`（无证据） |

最小充分性判据：quote 必须包含「主体 + 关系 + 客体」中至少足以验证该断言方向的原文成分；quote 越短越好，但不得截断到丢失关系方向。`validate.py` 会把 quote 归一化后与证据语料比对，产出 `locator_verified`/`locator_mismatch`/`quote_not_verbatim` 三种状态。

## 5. 断言粒度判据（拆得细）

1. 一条断言只允许**一个主体、一个关系、一个客体**。
2. 复合句在并列（和/以及/同时）、因果（导致/因此）、转折（但/然而）处**拆分**。
3. 条件、量词、时间/人群范围移入 `scope`，不并入断言主体。
4. 比较类断言保留**两臂与方向**（`subject=A, predicate=优于, object=B`，数值进 `scope` 或 `object`）。
5. 引用他人 vs 作者自研分列，`citation` 与 `finding` 不混。

## 6. 去重与合并规则

- 归一化 `subject||predicate||object` 完全相同 → 合并，保留最强证据，其余 locator 记入 `evidence.alt_locators`。
- 同主体、相反极性（或否定谓词）→ **两方都保留**，`uncertainty` 记 `source_conflict`，不静默择一。
- 同主体、不同关系 → 视为不同断言，不合并。

## 7. 支持强度与置信度映射

| support_level | 含义 | 典型 confidence |
|---|---|---|
| `fully_supported` | quote 直接含主体+关系+客体 | 0.85–0.99 |
| `partially_supported` | quote 仅含部分要素，需拼接 | 0.5–0.84 |
| `unsupported` | 有断言但找不到支撑片段 | ≤0.4 |
| `not_reported` | 材料未报告该内容 | 不写数字，`confidence=null` |

`not_reported` 是事实状态而非失败：它表示「材料未报告」，**不是**「不存在」。

## 8. 最小示意（示例，非正式案例）

```json
{
  "assertion_id": "a-0001",
  "text": "方法 A 的准确率高于方法 B",
  "subject": "方法 A",
  "predicate": "准确率高于",
  "object": "方法 B",
  "scope": "在测试集上",
  "relation_type": "comparison",
  "polarity": "positive",
  "evidence": {
    "quote": "方法 A 的准确率为 92.3%，高于方法 B 的 88.1%",
    "locator": "materials/paper.txt#par2",
    "evidence_type": "direct"
  },
  "support_level": "fully_supported",
  "confidence": 0.95,
  "source": "src-paper"
}
```
