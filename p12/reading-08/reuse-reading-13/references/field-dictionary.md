# 字段字典与抽取规则（Nanopublication）

本文档是 result.json 与证据语料的字段规范，SKILL.md 中「回退标准结构」即指本文档。字段名固定，值按材料如实填写。

## 1. 定位符（locator）语法

证据语料由 `scripts/main.py index` 生成，每条带稳定 locator，直接引用即可：

| 材料类型 | 语法 | 示例 | 含义 |
|---|---|---|---|
| PDF | `文件名#p页.par段` | `paper.pdf#p3.par2` | 第 3 页第 2 段 |
| 文本 | `文件名#b块号` | `materials/notes.md#b5` | 第 5 个非空块 |

引用时必须逐字引用 `text` 内容；不得自造不存在的 locator。同一指标多个来源不一致时，全部保留并标 `source_conflict`。

## 2. result.json 顶层字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `case_id` | string | 案例标识，必填 |
| `status` | string | `ok` / `partial` / `insufficient_evidence` / `input_error` |
| `assertions` | array | 原子断言列表（核心产物） |
| `evidence_map` | array | 断言→证据映射（若证据未内嵌于 assertion） |
| `answer_summary` | string | 人类可读摘要：结论、证据强度、缺口 |
| `sources` | array | 去重后的来源元数据 |
| `uncertainty` | array | 不确定项与缺口 |
| `pending_human` | array | 需人工接管项 |
| `errors` / `degradations` | array | 异常与降级记录 |
| `change_log` | array | `{ts, step, action, note}` 变更记录 |

## 3. assertion 对象字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `assertion_id` | 是 | 稳定 ID，如 `np-0001`，一次运行内唯一 |
| `text` | 是 | 单一、可独立判断真假的断言句（保留原文措辞） |
| `subject` | 是 | 主体（实体/对象/方法） |
| `predicate` | 是 | 关系/谓词 |
| `object` | 是 | 客体或值（含单位） |
| `scope` | 是 | 条件、限定、量词（人群/剂量/条件/统计量），不可省略 |
| `relation_type` | 是 | 受控词表取值（见第 4 节） |
| `evidence` | 是 | `{quote, locator, evidence_type}` |
| `support_level` | 是 | 见第 5 节 |
| `confidence` | 是 | `high` / `medium` / `low` |
| `confidence_basis` | 否 | 置信度依据（样本量、统计量、是否直接报告） |
| `source` | 是 | 来源元数据（见第 6 节） |

`evidence.evidence_type`：`direct`（原文直接给出）/ `inferred`（由原文简单推导，须在 `confidence_basis` 写明推导步骤）/ `aggregate`（多段合并，须列出全部 locator）。

## 4. 关系类型受控词表

取值限定为以下之一，映射不准时写 `other` 并在 `text` 中保留原句：

- `causes`：因果（导致/引起）
- `increases` / `decreases`：方向性效应
- `correlates_with`：相关
- `associated_with`：关联（未确定因果）
- `comprises`：构成/包含
- `measures`：测量/采用某方法
- `compares`：比较（高/低/相似，须带参照物）
- `equals`：等于/一致
- `locates`：位于/属于
- `has_value`：具有某数值/属性
- `applies_to`：适用于某条件/范围
- `reports`：论文报告/发现某结论

## 5. 断言粒度与支持度判据

**拆得细（粒度）**：一条断言 = 单主体 + 单关系 + 单客体；并列、转折（however）、因果链各拆成独立断言；比较类断言须同时保留两臂，不硬拆。拆完逐条问：能否单独判真假？不能则继续拆。

**对得上（最小充分证据）**：`quote` 取最短且足以支撑该断言的原文片段，不整段搬摘要；`locator` 必须指向真实存在位置；`inferred` 推断必须在 `confidence_basis` 写明推理链。

**support_level 取值**：

| 值 | 含义 |
|---|---|
| `supported` | 原文直接支持该断言 |
| `partial` | 原文部分支持，缺条件/量级/方向之一 |
| `unsupported` | 原文存在但不足以支持该断言 |
| `contradicted` | 原文有相反证据（须另标 `source_conflict`） |
| `not_reported` | 原文未报告，不写成事实 |

## 6. 来源元数据（source）

去重键 = `doi`（无则 `title+year`）。字段：`source_id`、`title`、`authors`（数组）、`year`、`doi`、`url`、`version`、`page_range`、`file`。**只填材料中出现的信息；缺失写 `not_reported`，不虚构 DOI/作者/年份。**

## 7. 去重与合并规则

1. 同一 `subject+predicate+object+scope` 视为重复，合并保留证据最充分（最小 quote + 最精确 locator）的一条，在 `change_log` 记录合并。
2. 主体相同、方向相反的断言不合并，两者保留并标 `source_conflict`。
3. 不同条件/人群/剂量下的数值**禁止合并**，分别成条并写清 `scope`。
4. 禁止跨文档串值（把 A 文的数值填到 B 文的断言里）。

## 8. 质量检查（五类缺陷，检测并记录）

1. **断言过宽**：一条断言含多个关系/未保留条件 → 拆。
2. **证据不足**：quote 不支持断言 → 降 `support_level`，不硬凑。
3. **关系类型错误**：相关写成因果 → 改 `associated_with`/`correlates_with`。
4. **主体混淆**：A 的结论安到 B 头上 → 校正 subject。
5. **来源缺失**：无 title/doi/authors → 标 `not_reported`，不编造。
