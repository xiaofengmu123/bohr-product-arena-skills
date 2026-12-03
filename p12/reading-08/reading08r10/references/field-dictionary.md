# 字段字典与受控词表

本文档定义 result.json 中每条断言（`assertions[]`）的字段语义、受控词表与抽取规则。脚本 `scripts/core_impl.py` 按此规范实现 lint 与校验。

## 1. 断言字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `assertion_id` | string | 是 | 确定性哈希 ID（内容+来源），重复运行不变 |
| `text` | string | 是 | 单条可判真伪的原子断言句 |
| `subject` | string | 是* | 断言主体（实体/对象/系统） |
| `relation` | string | 是 | 关系谓词（动词短语） |
| `object` | string | 是* | 断言客体（属性/结果/参照） |
| `scope` | string | 否 | 条件、量词、限定范围（如「体外实验」「n=120」） |
| `relation_type` | enum | 是 | 受控关系类型（见 §2） |
| `support_level` | enum | 是 | 证据支撑强度（见 §3） |
| `confidence` | enum | 是 | 置信度分级（见 §3） |
| `evidence` | object | 是 | 证据对象（见 §4） |
| `source_id` | string | 是* | 指向 `sources[]` 的来源标识 |
| `lint` | array | 否 | 脚本自动检查产生的告警码 |
| `locator_verified`/`source_conflict`/`corroborated_by` | — | 否 | 脚本自动附加的核验标记 |

`*` 表示：`relation_type=not_reported/conflict` 时 `object` 可缺省；来源未知时 `source_id` 可为空并触发 `missing_source` 告警，但不得虚构。

## 2. relation_type 受控词表

| 值 | 含义 |
|---|---|
| `asserts` | 作者主张/结论（默认） |
| `reports` | 报告他人或观测结果 |
| `finds` / `shows` | 研究发现/实验表明 |
| `measures` | 数值测量（量值+单位） |
| `compares` | 比较（保留两臂与参照物） |
| `predicts` | 预测 |
| `proposes` | 提出假说/方案 |
| `defines` | 定义 |
| `describes` | 描述方法/过程 |
| `infers` | 推断/间接结论 |
| `cites` | 引用他人工作 |
| `quantifies` | 量化关系 |
| `applies` | 方法/结论的适用 |
| `correlates` / `causes` | 相关/因果 |
| `negates` | 明确否定 |
| `not_reported` | 原文未报告（不作为事实陈述） |
| `conflict` | 来源间冲突 |

未命中词表的值会被脚本保留并告警 `unregistered_relation_type`，不得静默替换。

## 3. support_level 与 confidence

`support_level`：

- `direct`：逐字引文直接支撑断言。
- `indirect`：需经表格/图表/公式的推断支撑。
- `unsupported`：找不到支撑片段，保留断言并说明。
- `not_reported`：原文未报告该项。

`confidence`：`high` / `medium` / `low` / `unknown`。

一致性规则（脚本 lint）：`direct|indirect + low` 或 `unsupported|not_reported + high` 都判 `confidence_inconsistent`。

## 4. evidence 对象

```json
"evidence": {
  "quote": "逐字引文，最小充分片段",
  "locator": "materials/paper.md#p3.par2",
  "evidence_type": "quote | table | figure | equation | composite | none",
  "locator_verified": true
}
```

- `quote` 必须逐字，允许空白归一化匹配；脚本在语料中反向定位并回填 `locator`。
- `locator` 格式：`<相对路径>#p<页>.par<段>`；无页码的文本文件页号为 1。
- `locator_verified=false` 表示引文未在语料中命中，触发 `quote_not_verified`，供人工复核。

## 5. 粒度判据（拆得细）

一条断言只含一个主体 + 一个关系 + 一个客体：

1. 并列/转折/因果复合句拆成多条（连词：并且、同时、此外、但是、然而、因此、以及；`;`；`and/but/whereas/while/therefore`）。
2. 条件、量词、样本量、实验条件移入 `scope`，不进主句。
3. 比较类断言保留「比较臂 + 参照臂」，如「B 的活性高于 A」。
4. 数值断言必须携带单位与条件；单位缺失时在 `scope` 标注，不得补造。
5. 否定结果用 `relation_type=negates` 保留，不写成反向事实。

## 6. 证据最小充分性（对得上）

- 证据为支撑该断言的最短逐字片段；段落整段粘贴视为不充分。
- 证据与断言同源同位置；跨页/跨表证据标 `evidence_type=composite` 并列出全部 locator。
- 推断性证据标 `support_level=indirect`，与直接证据区分。

## 7. 来源与追溯（追得回）

`sources[]` 每项含 `source_id`、`title`、`authors`、`year`、`doi`、`version`、`url`；只填材料中真实出现的值，缺失字段留 `null` 或省略，不虚构。同一来源只出现一次，去重依据 `source_id`。

## 8. 去重与合并（脚本已实现）

- 断言 ID 由 `text+subject+relation+object+source_id` 的 SHA-1 哈希确定性生成。
- 完全相同的条目（同内容同来源）去重并记入 `degradations`。
- 同内容不同来源保留全部，互填 `corroborated_by`（互证，不判冲突）。
- 同主体同关系、不同客体的多条断言标 `source_conflict=true`，全部保留并写入 `uncertainty`。

## 9. 结构化示意（示例，非正式案例结果）

以下为字段形态示意，用于他人按同构复用；内容与任何正式案例无关，仅演示 schema 与证据定位方法。

```json
{
  "case_id": "example-0000",
  "status": "partial",
  "assertions": [
    {
      "assertion_id": "a-1f2a9b3c4d5e",
      "text": "化合物 A 在 37 摄氏度下的半衰期为 2.3 小时",
      "subject": "化合物 A",
      "relation": "measures",
      "object": "半衰期 2.3 小时",
      "scope": "37 摄氏度",
      "relation_type": "measures",
      "support_level": "direct",
      "confidence": "high",
      "evidence": {
        "quote": "化合物 A 在 37 摄氏度下的半衰期为 2.3 小时",
        "locator": "materials/example.md#p1.par2",
        "evidence_type": "quote",
        "locator_verified": true
      },
      "source_id": "example-md",
      "lint": []
    }
  ],
  "evidence_map": [
    {
      "assertion_id": "a-1f2a9b3c4d5e",
      "source_id": "example-md",
      "locator": "materials/example.md#p1.par2",
      "quote": "化合物 A 在 37 摄氏度下的半衰期为 2.3 小时",
      "support_level": "direct"
    }
  ],
  "answer_summary": "提取 1 条断言，状态 partial。",
  "sources": [
    {
      "source_id": "example-md",
      "title": "示意材料（非正式案例）",
      "authors": null,
      "year": null,
      "doi": null,
      "version": null,
      "url": null
    }
  ],
  "uncertainty": [],
  "pending_human": [],
  "change_log": [
    {"ts": "1970-01-01T00:00:00Z", "step": "skeleton",
     "action": "partial_skeleton_written", "note": "示例"}
  ],
  "errors": [],
  "degradations": []
}
```

复用说明：下游程序按 `assertions[].evidence.locator` 直接跳转原文；按 `evidence_map` 做断言→证据快速检索；按 `source_conflict`/`corroborated_by` 做来源一致性核验；缺失字段一律 `null`，不补造。

## 10. 已知边界与维护

- 本规范面向文本类科研材料；扫描版 PDF 无文本层时依赖平台 OCR/pdf-text 工具预提取，脚本不内置 OCR。
- 原子性判据为启发式：连词检测可能漏判或误判，`lint` 只告警、不强制拆分，最终拆分由 Agent 按 §5 规则执行。
- 词表可扩展：新增 `relation_type` 只需同步更新 `core_impl.py` 中的 `RELATION_TYPES`，脚本对未注册值降级保留并告警。
